"""PIPECO com a TESS AI (Pareto) no lugar do Gemini. O mesmo arquivo serve aos painéis de TV e de rádio.

Como funciona
-------------
A TESS recebe um texto e devolve um texto. Ela não executa as consultas do painel; por isso a conversa segue um
protocolo simples em JSON:

1. O painel manda as instruções do PIPECO (as mesmas do Gemini), a lista de consultas disponíveis, o histórico e a pergunta.
2. A TESS responde só com {"consultas": [{"ferramenta": "...", "args": {...}}]} quando precisa de números.
3. O painel executa essas consultas nos próprios dados (chat.executar) e devolve os resultados.
4. Repete até 6 vezes. Quando tem o que precisa, a TESS responde com {"resposta": "texto em markdown"}.

A TESS nunca vê a base inteira: só a pergunta, o histórico e o resultado das consultas que ela pediu.

Configuração (Secrets do Streamlit na demonstração; variáveis de ambiente no Labs)
-------------------------------------------------------------------------------
TESS_API_KEY         token da API (Bearer), gerado na TESS, inteiro como veio (obrigatório)
TESS_AGENTE_ID       id numérico do agente OU o nome dele (ex.: pipeco): com o nome, o painel procura o id sozinho (obrigatório)
TESS_WORKSPACE_ID    id do espaço de trabalho (o número de "w=" no endereço da TESS; vai no cabeçalho x-workspace-id)
TESS_MODELO          modelo a usar (opcional; sem ele vale o modelo configurado no agente)
TESS_MODELO_RESERVA  modelo alternativo quando o principal falha ou estoura o limite (opcional)
TESS_URL             endereço da API (opcional; padrão https://api.tess.im)
TESS_TEMPERATURA     opcional: um dos valores aceitos pela TESS: 0, 0.25, 0.5, 0.75 ou 1 (padrão 0, mais fiel ao formato JSON)
TESS_SISTEMA         "1" para mandar as instruções com o papel "system" (padrão: na primeira mensagem do usuário)
"""
import json
import re
import time

VERSAO_MODULO = "02/12/2026"
URL_PADRAO = "https://api.tess.im"
MAX_PASSOS = 6                 # rodadas de consultas por pergunta
MAX_CONSULTAS_POR_VEZ = 4      # consultas aceitas em cada rodada
MAX_RESULTADO = 14000          # caracteres de resultados devolvidos por rodada (o resto é cortado com aviso)
HISTORICO = 8                  # mensagens anteriores enviadas como contexto
TEMPO_LIMITE = 90              # segundos por chamada à API
CODIGOS_RESERVA = {408, 429, 500, 502, 503, 504}


class ErroTess(Exception):
    def __init__(self, codigo, msg=""):
        super().__init__(f"TESS {codigo}: {msg}")
        self.code = codigo


def configuracao(ler):
    """ler(nome) -> valor dos Secrets/ambiente. Devolve o dicionário de configuração ou None se faltar chave ou agente."""
    chave, agente = ler("TESS_API_KEY"), ler("TESS_AGENTE_ID")
    if not chave or not agente:
        return None
    return {"chave": str(chave).strip(), "agente": str(agente).strip(), "workspace": str(ler("TESS_WORKSPACE_ID") or "").strip() or None,
            "modelo": (ler("TESS_MODELO") or "").strip() or None, "temperatura": _temperatura(ler("TESS_TEMPERATURA")),
            "reserva": (ler("TESS_MODELO_RESERVA") or "").strip() or None, "url": (ler("TESS_URL") or URL_PADRAO).rstrip("/"),
            "sistema": str(ler("TESS_SISTEMA") or "").strip() in ("1", "true", "sim")}


TEMPERATURAS = ["0", "0.25", "0.5", "0.75", "1"]      # valores aceitos pela API da TESS


def _temperatura(v):
    """Aproxima para o valor aceito mais próximo ("0,2" -> "0.25"); vazio -> "0"."""
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return "0"
    return min(TEMPERATURAS, key=lambda t: abs(float(t) - x))


def rotulo(cfg, modelo=None):
    m = modelo or (cfg or {}).get("modelo")
    return f"TESS · {m}" if m else "TESS (modelo do agente)"


# ------------------------------------------------------------------------------------------------ chamada HTTP
def _extrai(j):
    """Texto, id e status da resposta da API (aceita o formato da TESS e o formato compatível com OpenAI)."""
    if isinstance(j, dict) and isinstance(j.get("responses"), list) and j["responses"]:
        r = j["responses"][0]
        return r.get("output"), r.get("id"), str(r.get("status") or "").lower()
    if isinstance(j, dict) and "output" in j:
        return j.get("output"), j.get("id"), str(j.get("status") or "").lower()
    if isinstance(j, dict) and j.get("choices"):
        return ((j["choices"][0] or {}).get("message") or {}).get("content"), j.get("id"), "succeeded"
    return None, (j or {}).get("id") if isinstance(j, dict) else None, ""


def _cabecalho(cfg):
    cab = {"Authorization": f"Bearer {cfg['chave']}", "Content-Type": "application/json", "Accept": "application/json"}
    if cfg.get("workspace"):
        cab["x-workspace-id"] = str(cfg["workspace"])
    return cab


_IDS = {}                      # nome do agente -> id numérico (procura uma vez por processo)
_TEMP_OK = {}                  # temperatura que a TESS aceitou (evita repetir as tentativas)


def _lista_agentes(j):
    """Itens da resposta de GET /agents (aceita {"data": [...]}, {"agents": [...]} ou uma lista)."""
    if isinstance(j, list):
        return j
    if isinstance(j, dict):
        for k in ("data", "agents", "items", "results"):
            v = j.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict) and isinstance(v.get("data"), list):
                return v["data"]
    return []


def id_agente(cfg, sessao=None):
    """TESS_AGENTE_ID numérico vai direto. Se for um nome (ex.: pipeco ou pipeco-Fl34y7), procura em GET /agents?q=nome."""
    ag = str(cfg["agente"]).strip()
    if ag.isdigit():
        return ag
    if ag in _IDS:
        return _IDS[ag]
    import requests
    s = sessao or requests
    busca = re.sub(r"-[A-Za-z0-9]{5,}$", "", ag)          # 'pipeco-Fl34y7' -> 'pipeco'
    try:
        r = s.get(f"{cfg['url']}/agents", params={"q": busca}, headers=_cabecalho(cfg), timeout=30)
    except Exception as ex:
        raise ErroTess(408, f"sem resposta ao procurar o agente ({ex.__class__.__name__})") from ex
    if r.status_code >= 400:
        raise ErroTess(r.status_code, "ao procurar o agente: " + (r.text or "")[:300])
    itens = [a for a in _lista_agentes(r.json()) if isinstance(a, dict) and a.get("id") is not None]
    norm = lambda t: re.sub(r"[^a-z0-9]", "", str(t or "").lower())   # noqa: E731
    alvo = {norm(ag), norm(busca)}
    exato = [a for a in itens if alvo & {norm(a.get(k)) for k in ("slug", "title", "name", "nome")}]
    escolhido = exato or (itens if len(itens) == 1 else None)
    if not escolhido:
        nomes = ", ".join(str(a.get("title") or a.get("name") or a.get("slug")) for a in itens[:5]) or "nenhum"
        raise ErroTess(404, f"agente '{ag}' não encontrado (encontrados: {nomes}); use o id numérico em TESS_AGENTE_ID")
    _IDS[ag] = str(escolhido[0]["id"])
    return _IDS[ag]


def enviar(mensagens, cfg, modelo=None, sessao=None):
    """Executa o agente da TESS com as mensagens e devolve o texto da resposta."""
    import requests
    s = sessao or requests
    cab = _cabecalho(cfg)
    corpo = {"messages": mensagens, "tools": "no-tools", "wait_execution": True}
    if modelo or cfg.get("modelo"):
        corpo["model"] = modelo or cfg["modelo"]
    url = f"{cfg['url']}/agents/{id_agente(cfg, s)}/execute"
    # temperatura: a configurada; se a TESS recusar, tenta sem o campo e depois com "1" (e guarda a que funcionou)
    tentativas = [_TEMP_OK["valor"]] if "valor" in _TEMP_OK else [cfg.get("temperatura") or "0", None, "1"]
    for k, temp in enumerate(tentativas):
        c = dict(corpo)
        if temp is not None:
            c["temperature"] = temp
        try:
            r = s.post(url, json=c, headers=cab, timeout=TEMPO_LIMITE)
        except Exception as ex:
            raise ErroTess(408, f"sem resposta da API ({ex.__class__.__name__})") from ex
        recusou_temp = r.status_code == 422 and "temperature" in (r.text or "").lower()
        if recusou_temp and k < len(tentativas) - 1:
            continue
        if r.status_code < 400:
            _TEMP_OK["valor"] = temp
        break
    if r.status_code >= 400:
        raise ErroTess(r.status_code, (r.text or "")[:300])
    texto, rid, status = _extrai(r.json())
    fim = time.time() + TEMPO_LIMITE
    while (texto is None or status in ("starting", "running", "pending", "queued")) and rid and time.time() < fim:
        time.sleep(1.5)                     # a execução ainda não terminou: consulta o andamento
        g = s.get(f"{cfg['url']}/agent-responses/{rid}", headers=cab, timeout=30)
        if g.status_code >= 400:
            raise ErroTess(g.status_code, (g.text or "")[:300])
        texto, _, status = _extrai(g.json())
    if status == "failed":
        raise ErroTess(500, "a execução do agente falhou")
    if texto is None:
        raise ErroTess(504, "a TESS não devolveu texto")
    return str(texto)


# ------------------------------------------------------------------------------------------------ protocolo
def protocolo(ferramentas):
    """Texto que ensina o formato da conversa e lista as consultas (nome, descrição e parâmetros)."""
    itens = []
    for nome, (_, desc, props, obrig) in ferramentas.items():
        itens.append(json.dumps({"ferramenta": nome, "descricao": desc, "parametros": props, "obrigatorios": obrig},
                                ensure_ascii=False))
    return ("\n\nCOMO CONSULTAR OS DADOS (obrigatório):\n"
            "Você NÃO tem os números de cabeça. Para obtê-los, responda APENAS com um JSON, sem texto antes ou depois:\n"
            '{"consultas": [{"ferramenta": "<nome>", "args": {<parâmetros>}}]}\n'
            f"Pode pedir até {MAX_CONSULTAS_POR_VEZ} consultas de uma vez. O painel executa e devolve uma mensagem que começa com "
            "RESULTADOS_DAS_CONSULTAS. Se precisar, peça novas consultas.\n"
            "Quando tiver o necessário, responda APENAS com:\n"
            '{"resposta": "<resposta final em markdown, em português, curta e direta>"}\n'
            "Use somente números que vieram dos resultados. Se a pergunta não pedir números (ex.: quem é você), responda direto "
            "com {\"resposta\": ...}.\n\nCONSULTAS DISPONÍVEIS (uma por linha, em JSON):\n" + "\n".join(itens))


def _json(texto):
    """Primeiro objeto JSON do texto (aceita bloco ```json ... ``` e texto em volta). None se não houver."""
    t = re.sub(r"```(?:json)?", "", str(texto or "")).strip()
    ini = t.find("{")
    while ini >= 0:
        prof, aspas, esc = 0, False, False
        for i in range(ini, len(t)):
            c = t[i]
            if aspas:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    aspas = False
                continue
            if c == '"':
                aspas = True
            elif c == "{":
                prof += 1
            elif c == "}":
                prof -= 1
                if prof == 0:
                    try:
                        return json.loads(t[ini:i + 1])
                    except ValueError:
                        break
        ini = t.find("{", ini + 1)
    return None


def _resultados(consultas):
    txt = json.dumps([{"ferramenta": c["ferramenta"], "args": c["args"], "resultado": c["resultado"]} for c in consultas],
                     ensure_ascii=False, default=str)
    if len(txt) > MAX_RESULTADO:
        txt = txt[:MAX_RESULTADO] + ' …[cortado: peça um período ou menos séries]'
    return "RESULTADOS_DAS_CONSULTAS:\n" + txt


def _uma_conversa(base, cfg, modelo, ferramentas, executar, fonte, enviar_fn):
    msgs = list(base)
    consultas = []
    for passo in range(MAX_PASSOS + 1):
        ultimo = passo == MAX_PASSOS
        if ultimo:
            msgs.append({"role": "user", "content": 'Limite de consultas atingido. Responda agora só com {"resposta": "..."} '
                                                    "usando os resultados que já tem."})
        texto = enviar_fn(msgs, cfg, modelo)
        j = _json(texto)
        if isinstance(j, dict) and j.get("resposta") is not None:
            return str(j["resposta"]).strip() or "Não consegui formular uma resposta.", consultas
        pedidos = j.get("consultas") if isinstance(j, dict) else None
        if not pedidos or ultimo:
            # resposta fora do formato: vale o texto como veio (sem o JSON)
            limpo = str(texto or "").strip()
            return (limpo if limpo and not limpo.startswith("{") else "Não consegui formular uma resposta. Tente de outro jeito."), consultas
        if isinstance(pedidos, dict):
            pedidos = [pedidos]
        feitas = []
        for p in list(pedidos)[:MAX_CONSULTAS_POR_VEZ]:
            nome = str((p or {}).get("ferramenta") or (p or {}).get("nome") or "")
            args = (p or {}).get("args") or (p or {}).get("argumentos") or {}
            res = executar(nome, args if isinstance(args, dict) else {}, fonte)
            feitas.append({"ferramenta": nome, "args": args, "resultado": res})
        consultas += feitas
        msgs.append({"role": "assistant", "content": texto})
        msgs.append({"role": "user", "content": _resultados(feitas)})
    return "Não consegui formular uma resposta.", consultas


def perguntar(pergunta, fonte, cfg, instrucoes, ferramentas, executar, historico=(), enviar_fn=None):
    """Pergunta -> (resposta em markdown, consultas [{'ferramenta', 'args', 'resultado'}], rótulo do modelo).

    instrucoes = chat.instrucoes(fonte); ferramentas = chat.FERRAMENTAS; executar = chat.executar.
    Se o modelo principal falhar (limite, fora do ar, tempo esgotado) e houver TESS_MODELO_RESERVA, refaz com ele."""
    enviar_fn = enviar_fn or enviar
    sistema = instrucoes + protocolo(ferramentas)
    if cfg.get("sistema"):
        base = [{"role": "system", "content": sistema}]
    else:
        base = [{"role": "user", "content": "[INSTRUÇÕES DO PAINEL]\n" + sistema + "\n[FIM DAS INSTRUÇÕES]"},
                {"role": "assistant", "content": '{"resposta": "Entendido."}'}]
    for q, t in list(historico)[-HISTORICO:]:
        if t:
            base.append({"role": "user" if q == "eu" else "assistant", "content": str(t)})
    base.append({"role": "user", "content": str(pergunta)})
    modelos = [cfg.get("modelo")] + ([cfg["reserva"]] if cfg.get("reserva") and cfg.get("reserva") != cfg.get("modelo") else [])
    for k, mod in enumerate(modelos):
        try:
            txt, consultas = _uma_conversa(base, cfg, mod, ferramentas, executar, fonte, enviar_fn)
            return txt, consultas, rotulo(cfg, mod)
        except ErroTess as ex:
            if k == len(modelos) - 1 or ex.code not in CODIGOS_RESERVA:
                raise
    raise RuntimeError("nenhum modelo disponível")


def diagnostico(ler):
    """Frase curta para a tela quando a TESS não está configurada (nunca mostra o token)."""
    faltam = [n for n in ("TESS_API_KEY", "TESS_AGENTE_ID", "TESS_WORKSPACE_ID") if not ler(n)]
    return "TESS conectada" if not faltam else "sem IA: falta configurar " + ", ".join(faltam)
