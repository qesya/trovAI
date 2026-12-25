"""Client unico per l'IA: configurazione, tentativi, ritmo, controllo delle risposte, registro."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from google.genai import types

from trovai_pipeline import ai_client as ac


def _response(text="[]", finish="STOP", block=None, candidates=True):
    cands = [SimpleNamespace(finish_reason=SimpleNamespace(name=finish))] if candidates else []
    feedback = SimpleNamespace(block_reason=SimpleNamespace(name=block)) if block else None
    return SimpleNamespace(text=text, candidates=cands, prompt_feedback=feedback)


class FakeProvider:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def _next(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def generate(self, **kwargs):
        return self._next(**kwargs)

    def embed(self, **kwargs):
        return self._next(**kwargs)


@pytest.fixture
def make_client(tmp_path):
    def make(answers, point="caratteristiche", **values):
        settings = ac.AISettings({"IA_REGISTRO_ERRORI": str(tmp_path / "errori.jsonl"),
                                  "IA_CHIAMATE_AL_MINUTO": "0", "IA_VETTORI_AL_MINUTO": "0", **values})
        sleeps: list[float] = []
        client = ac.AIClient(point, FakeProvider(answers), settings, sleep=sleeps.append)
        client.sleeps = sleeps  # type: ignore[attr-defined]
        return client
    return make


def _log(tmp_path):
    path = tmp_path / "errori.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


# --- configurazione

def test_modello_e_tempi_dalla_configurazione():
    settings = ac.AISettings({"IA_MODELLO": "m-base", "IA_MODELLO_FOTO": "m-foto", "FEED_ENRICHMENT_MODEL": "m-feed",
                              "IA_TIMEOUT_S": "50", "IA_TIMEOUT_FOTO_S": "20"})
    assert settings.model_for("foto", "chiesto") == "m-foto"
    assert settings.model_for("pulizia_feed", "chiesto") == "m-feed"       # vecchio nome ancora valido
    assert settings.model_for("occasioni", "chiesto") == "chiesto"
    assert settings.model_for("occasioni") == "m-base"
    assert settings.model_for("vettori", "altro") == "gemini-embedding-2"  # i vettori solo da IA_MODELLO_VETTORI
    assert (settings.timeout_for("foto"), settings.timeout_for("occasioni"), settings.timeout_for("vettori")) == (20, 50, 30)
    assert ac.AISettings({}).default_model == ac.AI_DEFAULTS["IA_MODELLO"]


def test_fornitore_sconosciuto_dice_quali_ci_sono():
    with pytest.raises(ac.AIError, match="IA_FORNITORE=altro"):
        ac.ai_client("foto", "k", settings=ac.AISettings({"IA_FORNITORE": "altro"}))


def test_il_fornitore_si_cambia_da_configurazione(monkeypatch):
    made = []
    monkeypatch.setitem(ac.PROVIDERS, "finto", lambda key: made.append(key) or FakeProvider([_response("{}")]))
    client = ac.ai_client("foto", "chiave", settings=ac.AISettings({"IA_FORNITORE": "finto"}))
    assert made == ["chiave"] and client.models.generate_content(contents="x").text == "{}"


# --- tipi di errore

@pytest.mark.parametrize("message, kind, nature", [
    ("429 RESOURCE_EXHAUSTED. Quota exceeded for metric: x, limit: 15. Please retry in 12.5s.",
     "429 troppe richieste al minuto", ac.TEMPORARY),
    ("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier", "429 quota del giorno finita o non inclusa nel piano", ac.NOT_RETRIED),
    ("429 RESOURCE_EXHAUSTED quota limit: 0", "429 quota del giorno finita o non inclusa nel piano", ac.NOT_RETRIED),
    ("429 RESOURCE_EXHAUSTED. You exceeded your current quota", "429 senza attesa indicata", ac.TEMPORARY),
    ("503 UNAVAILABLE. This model is currently experiencing high demand.", "503 servizio sovraccarico", ac.TEMPORARY),
    ("500 INTERNAL", "5xx errore del fornitore", ac.TEMPORARY),
    ("ReadTimeout: The read operation timed out", "timeout", ac.TEMPORARY),
    ("ConnectError: getaddrinfo failed", "rete", ac.TEMPORARY),
    ("400 INVALID_ARGUMENT. Unable to process input image.", "400 richiesta non valida", ac.NOT_RETRIED),
    ("400 API_KEY_INVALID. API key not valid", "401/403 chiave o permesso", ac.NOT_RETRIED),
    ("404 NOT_FOUND models/x", "404 modello non trovato", ac.NOT_RETRIED),
])
def test_classificazione(message, kind, nature):
    assert ac.classify(RuntimeError(message)) == (kind, nature)


# --- tentativi

def test_errori_temporanei_ritentati_con_attesa_crescente_e_casuale(make_client, tmp_path):
    busy = RuntimeError("503 UNAVAILABLE")
    client = make_client([busy, busy, busy, _response('[{"id": "1"}]')], IA_ATTESA_BASE_S="4", IA_ATTESA_MAX_S="60")
    client.rng.seed(1)
    assert client.models.generate_content(contents="x").text == '[{"id": "1"}]'
    waits = client.sleeps
    assert len(waits) == 3
    for attempt, wait in enumerate(waits, start=1):  # 4, 8, 16 secondi, ciascuno tra il 50% e il 100%
        assert 4 * 2 ** (attempt - 1) * 0.5 <= wait <= 4 * 2 ** (attempt - 1)
    log = _log(tmp_path)
    assert [r["tipo"] for r in log] == ["503 servizio sovraccarico"] * 3 and all(r["ritentato"] for r in log)


def test_attesa_suggerita_dal_fornitore_rispettata(make_client):
    client = make_client([RuntimeError("429 RESOURCE_EXHAUSTED Quota exceeded for metric x. Please retry in 30s."),
                          _response("{}")], IA_ATTESA_BASE_S="1")
    client.models.generate_content(contents="x")
    assert client.sleeps == [31.0]


def test_errori_da_non_ritentare_fermano_subito(make_client, tmp_path):
    client = make_client([RuntimeError("400 INVALID_ARGUMENT bad image"), _response()])
    with pytest.raises(ac.AIError) as stop:
        client.models.generate_content(contents="x")
    assert stop.value.kind == "400 richiesta non valida" and stop.value.attempts == 1
    assert client.sleeps == [] and "400 INVALID_ARGUMENT" in str(stop.value)
    assert _log(tmp_path)[0]["ritentato"] is False


def test_quota_senza_attesa_un_solo_nuovo_tentativo(make_client):
    quota = RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota")
    client = make_client([quota, quota, _response()])
    with pytest.raises(ac.AIError) as stop:
        client.models.generate_content(contents="x")
    assert stop.value.attempts == 2 and len(client.sleeps) == 1
    assert "RESOURCE_EXHAUSTED" in str(stop.value)  # brand_symbols lo riconosce ancora


def test_tentativi_finiti(make_client):
    client = make_client([RuntimeError("503 UNAVAILABLE")] * 3, IA_TENTATIVI="3")
    with pytest.raises(ac.AIError) as stop:
        client.models.generate_content(contents="x")
    assert stop.value.attempts == 3 and len(client.sleeps) == 2


# --- risposte

SCHEMA = types.Schema(type=types.Type.ARRAY, items=types.Schema(
    type=types.Type.OBJECT, required=["id"], properties={
        "id": types.Schema(type=types.Type.STRING),
        "certezza": types.Schema(type=types.Type.STRING, enum=["alta", "bassa"])}))
JSON_CONFIG = types.GenerateContentConfig(response_mime_type="application/json", response_schema=SCHEMA)


def test_schema_non_rispettato_una_correzione_poi_va(make_client, tmp_path):
    client = make_client([_response('[{"certezza": "alta"}]'), _response('[{"id": "1", "certezza": "alta"}]')])
    response = client.models.generate_content(contents=["domanda"], config=JSON_CONFIG)
    assert response.text == '[{"id": "1", "certezza": "alta"}]'
    second = client.provider.calls[1]["contents"]
    assert second[0] == "domanda" and "non era valida" in second[1] and "Field required" in second[1]
    record = _log(tmp_path)[0]
    assert record["tipo"] == "JSON fuori schema" and record["risposta_grezza"] == '[{"certezza": "alta"}]'


def test_schema_non_rispettato_due_volte_errore(make_client):
    client = make_client([_response('[{"id": "1", "certezza": "forse"}]'), _response("non json")])
    with pytest.raises(ac.AIInvalidResponse) as stop:
        client.models.generate_content(contents="domanda", config=JSON_CONFIG)
    assert isinstance(stop.value, ValueError) and stop.value.kind == "JSON non valido"


def test_risposta_troncata_o_bloccata_non_si_corregge(make_client):
    client = make_client([_response('[{"id": ', finish="MAX_TOKENS")])
    with pytest.raises(ac.AIInvalidResponse, match="troncata"):
        client.models.generate_content(contents="x", config=JSON_CONFIG)
    assert len(client.provider.calls) == 1
    client = make_client([_response("", block="SAFETY", candidates=False)])
    with pytest.raises(ac.AIInvalidResponse, match="bloccata"):
        client.models.generate_content(contents="x")


def test_schema_pydantic_e_limite_di_token(make_client):
    from pydantic import BaseModel

    class Colore(BaseModel):
        colore: str

    config = types.GenerateContentConfig(response_mime_type="application/json", response_schema=Colore)
    client = make_client([_response('{"colore": 3}'), _response('{"colore": "nero"}')], IA_MAX_TOKEN_USCITA="1000")
    client.models.generate_content(contents="x", config=config)
    sent = client.provider.calls[0]
    assert sent["config"].max_output_tokens == 1000 and sent["model"] == ac.AI_DEFAULTS["IA_MODELLO"]
    assert sent["timeout"] == 90


def test_vettori_usano_il_modello_dei_vettori(make_client):
    client = make_client([SimpleNamespace(embeddings=[])], point="vettori", IA_MODELLO_VETTORI="emb-x")
    client.models.embed_content(model="ignorato", contents="testo")
    assert client.provider.calls[0]["model"] == "emb-x" and client.provider.calls[0]["timeout"] == 30


def test_ritmo_uniforme_condiviso():
    times = [0.0]
    sleeps: list[float] = []
    pace = ac._Pace(30, 1, clock=lambda: times[0], sleep=sleeps.append)
    pace.reserve()
    pace.reserve()
    pace.reserve()
    assert sleeps == [2.0, 4.0]  # 30 al minuto: una ogni 2 secondi


def test_timeout_passato_al_client_gemini():
    config = ac.GeminiProvider._with_timeout(types.GenerateContentConfig(temperature=0), 12, "generate")
    assert config.http_options.timeout == 12000 and config.temperature == 0
    assert ac.GeminiProvider._with_timeout(None, 5, "embed").http_options.timeout == 5000


def test_json_con_errori_innocui_accettato_come_lo_ripara_il_punto(make_client):
    client = make_client([_response('Ecco:\n[{"id": "1",}]')])
    assert client.models.generate_content(contents="x", config=JSON_CONFIG).text.startswith("Ecco")


def test_impostazioni_ia_lette_anche_dall_ambiente(monkeypatch):
    monkeypatch.setenv("IA_MODELLO_FOTO", "dall-ambiente")
    assert ac.ai_settings().model_for("foto") == "dall-ambiente"


def test_json_oggetto_con_lista_dentro_resta_oggetto():
    assert ac.lenient_json('Ecco: {"a": [1, 2,],}') == {"a": [1, 2]}
    assert ac.lenient_json('[{"a": 1}]') == [{"a": 1}]


def test_chiamate_e_token_contati_per_il_riepilogo(make_client):
    ac.reset_usage()
    answer = _response('{"a": 1}')
    answer.usage_metadata = SimpleNamespace(prompt_token_count=120, candidates_token_count=30)
    client = make_client([RuntimeError("503 UNAVAILABLE"), answer], point="occasioni", IA_MODELLO="m")
    client.models.generate_content(contents="x")
    assert ac.usage_snapshot() == {("occasioni", "m"): {"chiamate": 2, "errori": 1, "token_in": 120, "token_out": 30}}
    ac.reset_usage()


# --- modello forte (OpenAI) per l'analisi profonda ---------------------------------------------

class FakeResponses:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.reply


def test_fornitore_per_punto_e_chiave_openai():
    settings = ac.AISettings({"IA_FORNITORE_PROFONDA": "OpenAI", "IA_MODELLO_PROFONDA": "gpt-6.3-astra"})
    assert (settings.provider_for("profonda"), settings.provider_for("foto")) == ("openai", "gemini")
    assert settings.model_for("profonda") == "gpt-6.3-astra"
    # Senza chiave nessuna chiamata parte: errore chiaro.
    with pytest.raises(ac.AIError, match="Manca OPENAI_API_KEY"):
        ac.ai_client("profonda", "chiave-gemini", settings=settings)


def test_openai_con_foto_e_schema_risponde_come_gemini(tmp_path):
    reply = SimpleNamespace(output_text='{"soggetti": ["tigre"]}', incomplete_details=None,
                            usage=SimpleNamespace(input_tokens=1200, output_tokens=40))
    fake = SimpleNamespace(responses=FakeResponses(reply))
    provider = ac.OpenAIProvider("k", client=fake)
    schema = types.Schema(type=types.Type.OBJECT, properties={
        "soggetti": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
        "testo": types.Schema(type=types.Type.STRING, nullable=True)})
    settings = ac.AISettings({"IA_REGISTRO_ERRORI": str(tmp_path / "e.jsonl")})
    client = ac.AIClient("profonda", provider, settings)
    response = client.models.generate_content(
        model="gpt-6.3-astra", contents=["Analizza la grafica", types.Part.from_bytes(data=b"\xff\xd8x", mime_type="image/jpeg")],
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0))
    assert response.text == '{"soggetti": ["tigre"]}'
    sent = fake.responses.calls[0]
    content = sent["input"][0]["content"]
    assert content[0] == {"type": "input_text", "text": "Analizza la grafica"}
    assert content[1]["type"] == "input_image" and content[1]["image_url"].startswith("data:image/jpeg;base64,")
    json_schema = sent["text"]["format"]["schema"]
    assert json_schema["type"] == "object" and json_schema["properties"]["testo"]["type"] == ["string", "null"]
    assert sent["temperature"] == 0 and sent["timeout"] > 0


def test_openai_risposta_troncata_e_credito_finito():
    truncated = ac._OpenAIReply(SimpleNamespace(output_text='{"a"', incomplete_details=SimpleNamespace(reason="max_output_tokens"),
                                                usage=None))
    assert ac._response_problem(truncated) == "risposta troncata (spazio di uscita finito)"
    assert ac.classify(RuntimeError("Error code: 429 - {'error': {'code': 'insufficient_quota'}}"))[1] == ac.NOT_RETRIED
    with pytest.raises(ac.AIError):
        ac.OpenAIProvider("k", client=object()).embed(model="m", contents="x", config=None, timeout=1)
