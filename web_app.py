"""
Servidor Web Local do Estúdio de Criação Musical & Videoclipes com IA
---------------------------------------------------------------------
• Geração Musical Multi-Motor: Suno (AIMusicAPI), Google Lyria (Gemini API),
  MiniMax Music (Fal.ai) e ACE-Step (Fal.ai).
• Estúdio de Videoclipes IA:
  - Análise completa da música e geração de roteiro de cenas (Google Gemini)
  - Geração, remoção e correção individual de cenas (Microsoft Foundry FLUX.2-pro)
  - Montagem do videoclipe final (FFmpeg no servidor ou renderizador no navegador)
"""

import base64
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from compositor import TEMPLATES_LETRAS
from gerador_clipe import (
    DIR_MUSICAS_PADRAO,
    DIR_SAIDA_CLIPES,
    EXTENSOES_AUDIO,
    FORMATOS_VIDEO,
    GeminiClipeDirector,
    MicrosoftFoundryFluxClient,
    buscar_contexto_auxiliar,
    encontrar_ffmpeg,
    montar_referencias_flux_para_cena,
    montar_video_ffmpeg,
    salvar_todos_artefatos,
    segundos_para_tempo,
    slugify,
    tempo_para_segundos,
)

PORT = 8080
BASE_DIR = Path(__file__).parent.resolve()
OUTPUT_DIR = BASE_DIR / "outputs"
MUSICAS_CLIPE_DIR = BASE_DIR / DIR_MUSICAS_PADRAO
CLIPES_DIR = BASE_DIR / DIR_SAIDA_CLIPES

OUTPUT_DIR.mkdir(exist_ok=True)
MUSICAS_CLIPE_DIR.mkdir(exist_ok=True)
CLIPES_DIR.mkdir(parents=True, exist_ok=True)
PROJETO_JSON_LOCK = threading.Lock()
_ENV_ULTIMO_MTIME = 0.0


def carregar_env(sobrescrever: bool = False):
    global _ENV_ULTIMO_MTIME
    env_path = BASE_DIR / ".env"
    if env_path.exists():
        try:
            _ENV_ULTIMO_MTIME = env_path.stat().st_mtime
        except OSError:
            pass
        with open(env_path, "r", encoding="utf-8") as f:
            for linha in f:
                linha = linha.strip()
                if linha and not linha.startswith("#") and "=" in linha:
                    chave, valor = linha.split("=", 1)
                    chave = chave.strip()
                    valor = valor.strip().strip('"').strip("'")
                    if chave and (sobrescrever or chave not in os.environ):
                        os.environ[chave] = valor


def recarregar_env_se_alterado():
    """Recarrega o arquivo .env automaticamente se ele foi editado em disco."""
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    try:
        mtime = env_path.stat().st_mtime
        if mtime != _ENV_ULTIMO_MTIME:
            carregar_env(sobrescrever=True)
    except OSError:
        pass


def salvar_env_chaves(atualizacoes: dict):
    """Atualiza ou adiciona chaves no arquivo .env e em os.environ."""
    env_path = BASE_DIR / ".env"
    linhas = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    restantes = {k: v for k, v in atualizacoes.items() if v is not None and str(v).strip() != ""}

    novas_linhas = []
    for linha in linhas:
        strip = linha.strip()
        if strip and not strip.startswith("#") and "=" in strip:
            chave_atual = strip.split("=", 1)[0].strip()
            if chave_atual in restantes:
                valor = str(restantes.pop(chave_atual)).strip()
                novas_linhas.append(f"{chave_atual}={valor}")
                os.environ[chave_atual] = valor
                continue
        novas_linhas.append(linha)

    for chave, valor in restantes.items():
        val_str = str(valor).strip()
        novas_linhas.append(f"{chave}={val_str}")
        os.environ[chave] = val_str

    env_path.write_text("\n".join(novas_linhas) + "\n", encoding="utf-8")


carregar_env()


def criar_contexto_ssl():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _chave_valida(valor: str, placeholders: tuple = ("", "sua_chave_aqui", "sua_chave_gemini_aqui", "sua_chave_foundry_aqui")) -> bool:
    v = (valor or "").strip()
    return bool(v) and v not in placeholders and "seu-recurso" not in v


def _sanitizar_projeto_id(projeto_id: str) -> str:
    pid = (projeto_id or "").strip()
    if not pid or "/" in pid or "\\" in pid or ".." in pid:
        raise ValueError("Identificador de projeto inválido.")
    return pid


def _caminho_web_relativo(caminho: Path) -> str:
    try:
        rel = caminho.resolve().relative_to(BASE_DIR)
        return "/" + rel.as_posix()
    except ValueError:
        return ""


def _resolver_audio_web(audio_ref: str) -> Path:
    """Resolve um caminho web (/outputs/..., /musicas_clipe/...) ou caminho local para Path."""
    ref = unquote((audio_ref or "").strip())
    if not ref:
        raise ValueError("Caminho do áudio não informado.")

    candidato_rel = BASE_DIR / ref.lstrip("/")
    if candidato_rel.is_file():
        return candidato_rel.resolve()

    candidato_abs = Path(ref)
    if candidato_abs.is_file():
        return candidato_abs.resolve()

    for pasta in (MUSICAS_CLIPE_DIR, OUTPUT_DIR):
        c = pasta / Path(ref).name
        if c.is_file():
            return c.resolve()

    raise FileNotFoundError(f"Arquivo de áudio não encontrado: {ref}")


def _carregar_projeto_clipe(projeto_id: str):
    pid = _sanitizar_projeto_id(projeto_id)
    pasta = CLIPES_DIR / pid
    arq_json = pasta / "roteiro_clipe.json"
    if not arq_json.is_file():
        raise FileNotFoundError(f"Projeto de clipe não encontrado: {pid}")
    roteiro = json.loads(arq_json.read_text(encoding="utf-8"))
    return pid, pasta, roteiro


def _enriquecer_projeto_para_ui(projeto_id: str, pasta: Path, roteiro: dict) -> dict:
    """Adiciona URLs web prontas para o frontend renderizar imagens, personagens, áudio e vídeo."""
    dados = json.loads(json.dumps(roteiro))
    meta = dados.setdefault("_metadados", {})
    dados.setdefault("personagens", [])

    audio_orig = meta.get("caminho_audio_original", "")
    audio_web = ""
    if audio_orig:
        p = Path(audio_orig)
        if p.is_file():
            audio_web = _caminho_web_relativo(p)
    if not audio_web and meta.get("arquivo_audio"):
        for pasta_a in (OUTPUT_DIR, MUSICAS_CLIPE_DIR):
            cand = pasta_a / meta["arquivo_audio"]
            if cand.is_file():
                audio_web = _caminho_web_relativo(cand)
                break

    for pers in dados.get("personagens", []):
        ref_rel = pers.get("imagem_referencia")
        if ref_rel:
            ref_path = pasta / ref_rel
            if ref_path.is_file():
                mtime = int(ref_path.stat().st_mtime)
                pers["imagem_url"] = f"/outputs/clipes/{projeto_id}/{ref_rel}?v={mtime}"
            else:
                pers["imagem_referencia"] = None
                pers["imagem_url"] = None
        else:
            pers["imagem_url"] = None

    for cena in dados.get("cenas", []):
        cena.setdefault("personagens_na_cena", [])
        img_rel = cena.get("imagem_gerada")
        if img_rel:
            img_path = pasta / img_rel
            if img_path.is_file():
                mtime = int(img_path.stat().st_mtime)
                cena["imagem_url"] = f"/outputs/clipes/{projeto_id}/{img_rel}?v={mtime}"
            else:
                cena["imagem_gerada"] = None
                cena["imagem_url"] = None
        else:
            cena["imagem_url"] = None

    video_url = None
    video_arquivo = meta.get("video_final")
    if video_arquivo and (pasta / video_arquivo).is_file():
        mtime = int((pasta / video_arquivo).stat().st_mtime)
        video_url = f"/outputs/clipes/{projeto_id}/{video_arquivo}?v={mtime}"
    else:
        for candidato_vid in ("clipe_final.mp4", "clipe_final.webm"):
            if (pasta / candidato_vid).is_file():
                mtime = int((pasta / candidato_vid).stat().st_mtime)
                video_url = f"/outputs/clipes/{projeto_id}/{candidato_vid}?v={mtime}"
                meta["video_final"] = candidato_vid
                break

    return {
        "projeto_id": projeto_id,
        "pasta": str(pasta.resolve()),
        "audio_url": audio_web,
        "video_url": video_url,
        "storyboard_url": f"/outputs/clipes/{projeto_id}/storyboard.html",
        "roteiro_md_url": f"/outputs/clipes/{projeto_id}/roteiro_clipe.md",
        "roteiro": dados,
    }


def _salvar_foto_personagem_b64(pasta_projeto: Path, pers_id: str, imagem_b64: str, filename: str = "ref.png", revisao: int = 1) -> str:
    """Decodifica base64 de imagem de referência e salva em outputs/clipes/<projeto>/personagens/."""
    raw = (imagem_b64 or "").strip()
    ext = Path(filename or "ref.png").suffix.lower().lstrip(".")
    if raw.startswith("data:"):
        cabecalho, raw = raw.split(",", 1)
        if "jpeg" in cabecalho or "jpg" in cabecalho:
            ext = "jpg"
        elif "webp" in cabecalho:
            ext = "webp"
        elif "png" in cabecalho:
            ext = "png"
    if ext not in ("png", "jpg", "jpeg", "webp"):
        ext = "png"

    pasta_pers = pasta_projeto / "personagens"
    pasta_pers.mkdir(parents=True, exist_ok=True)
    nome_arq = f"{slugify(pers_id, max_len=28)}_v{revisao}.{ext}"
    (pasta_pers / nome_arq).write_bytes(base64.b64decode(raw))
    return f"personagens/{nome_arq}"


def listar_musicas_disponiveis():
    """Lista todas as músicas de musicas_clipe/ e outputs/ para o Estúdio de Clipes."""
    lista = []
    vistos = set()
    for origem, pasta in (("musicas_clipe", MUSICAS_CLIPE_DIR), ("outputs", OUTPUT_DIR)):
        if not pasta.exists():
            continue
        arquivos = sorted(
            [p for p in pasta.iterdir() if p.is_file() and p.suffix.lower() in EXTENSOES_AUDIO],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for arq in arquivos:
            chave = str(arq.resolve())
            if chave in vistos:
                continue
            vistos.add(chave)
            lista.append({
                "nome": arq.name,
                "titulo": arq.stem.replace("_", " "),
                "origem": origem,
                "arquivo": f"/{origem}/{arq.name}",
                "tamanho_mb": round(arq.stat().st_size / (1024 * 1024), 2),
            })
    return lista


def listar_projetos_clipes():
    """Lista projetos de videoclipe já criados em outputs/clipes/."""
    projetos = []
    if not CLIPES_DIR.exists():
        return projetos

    pastas = sorted(
        [p for p in CLIPES_DIR.iterdir() if p.is_dir() and (p / "roteiro_clipe.json").is_file()],
        key=lambda p: (p / "roteiro_clipe.json").stat().st_mtime,
        reverse=True,
    )
    for pasta in pastas:
        try:
            roteiro = json.loads((pasta / "roteiro_clipe.json").read_text(encoding="utf-8"))
            cenas = roteiro.get("cenas", [])
            com_img = sum(1 for c in cenas if c.get("imagem_gerada") and (pasta / c["imagem_gerada"]).is_file())
            meta = roteiro.get("_metadados", {})
            analise = roteiro.get("analise_musical", {})
            tem_video = any((pasta / v).is_file() for v in ("clipe_final.mp4", "clipe_final.webm"))
            projetos.append({
                "projeto_id": pasta.name,
                "titulo": analise.get("titulo_sugerido") or meta.get("arquivo_audio") or pasta.name,
                "arquivo_audio": meta.get("arquivo_audio", ""),
                "gerado_em": meta.get("gerado_em", ""),
                "formato": meta.get("formato", "16:9"),
                "total_cenas": len(cenas),
                "cenas_com_imagem": com_img,
                "tem_video": tem_video,
            })
        except Exception:
            pass
    return projetos


def obter_biblioteca_musicas():
    """Retorna as músicas já geradas em outputs/ com seus prompts reais e os exemplos prontos."""
    musicas_geradas = []

    resultado_json = OUTPUT_DIR / "resultado_musica.json"
    dados_suno = []
    if resultado_json.exists():
        try:
            with open(resultado_json, "r", encoding="utf-8") as f:
                conteudo = json.load(f)
                dados_suno = conteudo.get("data", [])
        except Exception:
            pass

    arquivos_audio = sorted(
        [p for p in OUTPUT_DIR.iterdir() if p.is_file() and p.suffix.lower() in EXTENSOES_AUDIO],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for audio_arq in arquivos_audio:
        nome_base = audio_arq.stem
        capa_local = OUTPUT_DIR / f"{nome_base}_Capa.jpeg"
        if not capa_local.exists():
            capa_local = None

        meta_json = OUTPUT_DIR / f"{nome_base}.json"
        if meta_json.exists():
            try:
                with open(meta_json, "r", encoding="utf-8") as mf:
                    meta = json.load(mf)
            except Exception:
                meta = {}
        else:
            meta = next(
                (
                    d
                    for d in dados_suno
                    if d.get("title", "").lower() in nome_base.lower()
                    or (nome_base.endswith("_1") and dados_suno.index(d) == 0)
                    or (nome_base.endswith("_2") and dados_suno.index(d) == 1)
                ),
                {},
            )

        musicas_geradas.append({
            "id": meta.get("clip_id", nome_base),
            "titulo": meta.get("title", nome_base.replace("_", " ")),
            "arquivo": f"/outputs/{audio_arq.name}",
            "arquivo_nome": audio_arq.name,
            "capa": f"/outputs/{capa_local.name}" if capa_local else meta.get("image_url"),
            "tags": meta.get("tags", "brazilian pop rock, electric guitar, passionate male vocals, 125 bpm"),
            "negative_tags": meta.get("negative_tags", ""),
            "letra": meta.get("lyrics", ""),
            "motor": meta.get("motor") or (f"Suno ({meta.get('mv', 'chirp-v3-5')})" if meta.get("mv") else "Local Audio"),
            "duracao": meta.get("duration", ""),
        })

    exemplos = []
    for chave, tpl in TEMPLATES_LETRAS.items():
        exemplos.append({
            "id": chave,
            "titulo": tpl["titulo"],
            "tags": tpl["tags"],
            "negative_tags": tpl.get("negative_tags", ""),
            "letra": tpl["letra"],
        })

    return {"musicas_geradas": musicas_geradas, "exemplos": exemplos}


class MusicHandler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".ogg": "audio/ogg",
        ".flac": "audio/flac",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def _ler_json_corpo(self) -> dict:
        tamanho = int(self.headers.get("Content-Length", 0))
        if tamanho <= 0:
            return {}
        corpo = self.rfile.read(tamanho).decode("utf-8")
        return json.loads(corpo) if corpo.strip() else {}

    def _responder_json(self, dados, status=200):
        payload = json.dumps(dados, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        recarregar_env_se_alterado()
        parsed = urlparse(self.path)
        rota = parsed.path
        query = parse_qs(parsed.query)

        if rota == "/" or rota == "/index.html":
            index_path = BASE_DIR / "web" / "index.html"
            conteudo = index_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self.send_header("Content-Length", str(len(conteudo)))
            self.end_headers()
            self.wfile.write(conteudo)
            return

        if rota == "/web/app.js":
            js_path = BASE_DIR / "web" / "app.js"
            conteudo = js_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self.send_header("Content-Length", str(len(conteudo)))
            self.end_headers()
            self.wfile.write(conteudo)
            return

        if rota == "/api/status":
            api_key = os.getenv("AI_MUSIC_API_KEY", "").strip()
            self._responder_json({"has_api_key": _chave_valida(api_key)})
            return

        if rota == "/api/config-chaves":
            self._responder_json({
                "env_status": {
                    "ai_music_api_key": _chave_valida(os.getenv("AI_MUSIC_API_KEY", "")),
                    "gemini_api_key": _chave_valida(os.getenv("GEMINI_API_KEY", "")),
                    "foundry_endpoint": _chave_valida(
                        os.getenv("AZURE_FOUNDRY_ENDPOINT", "") or os.getenv("AZURE_FOUNDRY_FLUX_ENDPOINT", "")
                    ),
                    "foundry_api_key": _chave_valida(
                        os.getenv("AZURE_FOUNDRY_API_KEY", "") or os.getenv("AZURE_API_KEY", "")
                    ),
                },
                "defaults": {
                    "gemini_model": os.getenv("GEMINI_MODEL", "gemini-4-neon"),
                    "foundry_endpoint": os.getenv("AZURE_FOUNDRY_ENDPOINT", "") or os.getenv("AZURE_FOUNDRY_FLUX_ENDPOINT", ""),
                    "foundry_model": os.getenv("AZURE_FOUNDRY_FLUX_MODEL", "FLUX.2-pro"),
                    "foundry_api_version": os.getenv("AZURE_FOUNDRY_API_VERSION", "preview"),
                },
            })
            return

        if rota == "/api/biblioteca":
            self._responder_json(obter_biblioteca_musicas())
            return

        if rota == "/api/clipe/status":
            self._responder_json({
                "ffmpeg_disponivel": bool(encontrar_ffmpeg()),
                "musicas": listar_musicas_disponiveis(),
                "projetos": listar_projetos_clipes(),
            })
            return

        if rota == "/api/clipe/projeto":
            projeto_id = query.get("id", [""])[0]
            try:
                pid, pasta, roteiro = _carregar_projeto_clipe(projeto_id)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=404)
            return

        if rota.startswith("/api/status-task"):
            task_id = query.get("taskId", [""])[0] or query.get("id", [""])[0]
            motor = query.get("motor", ["aimusicapi"])[0]
            token_ui = query.get("token", [""])[0].strip()
            status_url = query.get("statusUrl", [""])[0].strip()
            response_url = query.get("responseUrl", [""])[0].strip()

            ssl_ctx = criar_contexto_ssl()

            if motor in ("fal_minimax", "fal_acestep") and status_url:
                headers_fal = {
                    "Authorization": f"Key {token_ui}",
                    "User-Agent": "Mozilla/5.0",
                }
                try:
                    req = urllib.request.Request(status_url, headers=headers_fal, method="GET")
                    with urllib.request.urlopen(req, timeout=20, context=ssl_ctx) as resp:
                        st_data = json.loads(resp.read().decode("utf-8"))

                    if st_data.get("status") == "COMPLETED" and response_url:
                        req_res = urllib.request.Request(response_url, headers=headers_fal, method="GET")
                        with urllib.request.urlopen(req_res, timeout=20, context=ssl_ctx) as resp_r:
                            res_data = json.loads(resp_r.read().decode("utf-8"))
                        audio_url = (res_data.get("audio") or {}).get("url") or (res_data.get("audio_file") or {}).get("url")
                        self._responder_json({"status": "COMPLETED", "audio_url": audio_url, "raw": res_data})
                        return

                    self._responder_json(st_data)
                    return
                except Exception as e:
                    self._responder_json({"status": "processing", "erro": str(e)})
                    return

            api_key = token_ui or os.getenv("AI_MUSIC_API_KEY", "").strip()
            headers_api = {
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            }
            rotas_check = [
                f"https://api.aimusicapi.ai/api/v1/sonic/task/{task_id}",
                f"https://api.aimusicapi.ai/api/v1/producer/task/{task_id}",
            ]

            for r in rotas_check:
                try:
                    req = urllib.request.Request(r, headers=headers_api, method="GET")
                    with urllib.request.urlopen(req, timeout=20, context=ssl_ctx) as resp:
                        resultado_task = json.loads(resp.read().decode("utf-8"))
                        self._responder_json(resultado_task)
                        return
                except Exception:
                    pass

            self._responder_json({"status": "processing"})
            return

        if rota.startswith("/api/download"):
            url_audio = query.get("url", [""])[0].strip()
            nome = query.get("nome", ["musica.mp3"])[0].strip()

            if not url_audio:
                self.send_response(400)
                self.end_headers()
                return

            if "api.aimusicapi.ai/api/v1/stream/" in url_audio:
                clip_id = url_audio.rstrip("/").split("/")[-1]
                url_audio = f"https://files.aimusicapi.ai/stems/{clip_id}.mp3"

            if url_audio.startswith("/outputs/"):
                arq_local = OUTPUT_DIR / Path(unquote(url_audio)).name
                if arq_local.exists():
                    conteudo = arq_local.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.send_header("Content-Disposition", f'attachment; filename="{nome}"')
                    self.send_header("Content-Length", str(len(conteudo)))
                    self.end_headers()
                    self.wfile.write(conteudo)
                    return

            try:
                ssl_ctx = criar_contexto_ssl()
                req = urllib.request.Request(url_audio, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=60, context=ssl_ctx) as resp:
                    conteudo = resp.read()
                nome_seguro = Path(nome).name or "musica.mp3"
                (OUTPUT_DIR / nome_seguro).write_bytes(conteudo)

                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Disposition", f'attachment; filename="{nome_seguro}"')
                self.send_header("Content-Length", str(len(conteudo)))
                self.end_headers()
                self.wfile.write(conteudo)
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(str(e).encode("utf-8"))
            return

        return super().do_GET()

    def do_POST(self):
        recarregar_env_se_alterado()
        rota = urlparse(self.path).path

        try:
            dados = self._ler_json_corpo()
        except Exception as e:
            self._responder_json({"sucesso": False, "erro": f"JSON inválido: {e}"}, status=400)
            return

        # =====================================================================
        # CONFIGURAÇÃO DE CHAVES E TOKENS (.env)
        # =====================================================================
        if rota == "/api/config-chaves":
            try:
                mapa = {
                    "AI_MUSIC_API_KEY": dados.get("ai_music_api_key"),
                    "GEMINI_API_KEY": dados.get("gemini_api_key"),
                    "GEMINI_MODEL": dados.get("gemini_model"),
                    "AZURE_FOUNDRY_ENDPOINT": dados.get("foundry_endpoint"),
                    "AZURE_FOUNDRY_API_KEY": dados.get("foundry_api_key"),
                    "AZURE_FOUNDRY_FLUX_MODEL": dados.get("foundry_model"),
                    "AZURE_FOUNDRY_API_VERSION": dados.get("foundry_api_version"),
                }
                salvar_env_chaves(mapa)
                self._responder_json({"sucesso": True, "mensagem": "Chaves e configurações salvas no arquivo .env!"})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        # =====================================================================
        # ESTÚDIO DE CLIPE — UPLOAD / GARANTIR ÁUDIO LOCAL
        # =====================================================================
        if rota == "/api/clipe/upload-musica":
            try:
                filename = Path(dados.get("filename", "musica.mp3")).name
                data_b64 = dados.get("data_b64", "")
                if not data_b64:
                    raise ValueError("Conteúdo de áudio vazio.")
                if "," in data_b64:
                    data_b64 = data_b64.split(",", 1)[1]
                ext = Path(filename).suffix.lower()
                if ext not in EXTENSOES_AUDIO:
                    raise ValueError(f"Formato '{ext}' não suportado. Use: {', '.join(sorted(EXTENSOES_AUDIO))}")

                nome_limpo = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename).stem).strip("_") or "musica"
                destino = MUSICAS_CLIPE_DIR / f"{nome_limpo}{ext}"
                destino.write_bytes(base64.b64decode(data_b64))
                self._responder_json({
                    "sucesso": True,
                    "arquivo": f"/musicas_clipe/{destino.name}",
                    "nome": destino.name,
                })
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=400)
            return

        if rota == "/api/clipe/garantir-audio-local":
            try:
                url_audio = (dados.get("url") or "").strip()
                titulo = (dados.get("titulo") or "Musica_Gerada").strip()
                tags = dados.get("tags") or ""
                letra = dados.get("letra") or ""
                motor = dados.get("motor") or "IA Musical"

                if not url_audio:
                    raise ValueError("URL da música não informada.")

                if url_audio.startswith("/outputs/") or url_audio.startswith("/musicas_clipe/"):
                    caminho = _resolver_audio_web(url_audio)
                    self._responder_json({"sucesso": True, "arquivo": _caminho_web_relativo(caminho), "nome": caminho.name})
                    return

                if "api.aimusicapi.ai/api/v1/stream/" in url_audio:
                    clip_id = url_audio.rstrip("/").split("/")[-1]
                    url_audio = f"https://files.aimusicapi.ai/stems/{clip_id}.mp3"

                ssl_ctx = criar_contexto_ssl()
                req = urllib.request.Request(url_audio, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=90, context=ssl_ctx) as resp:
                    conteudo = resp.read()

                nome_limpo = slugify(titulo, max_len=40) or "musica"
                nome_arq = f"{nome_limpo}_{int(time.time())}.mp3"
                destino = OUTPUT_DIR / nome_arq
                destino.write_bytes(conteudo)

                (OUTPUT_DIR / f"{destino.stem}.json").write_text(
                    json.dumps(
                        {"title": titulo, "tags": tags, "lyrics": letra, "motor": motor, "arquivo": f"/outputs/{nome_arq}"},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                self._responder_json({"sucesso": True, "arquivo": f"/outputs/{nome_arq}", "nome": nome_arq})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        # =====================================================================
        # ESTÚDIO DE CLIPE — PASSO 1: GERAR ROTEIRO + PROMPTS (GEMINI)
        # =====================================================================
        if rota == "/api/clipe/gerar-roteiro":
            try:
                gemini_key = (dados.get("gemini_api_key") or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
                gemini_model = (dados.get("gemini_model") or "").strip() or os.getenv("GEMINI_MODEL", "gemini-4-neon").strip()
                musica_ref = (dados.get("musica") or "").strip()
                estilo = (dados.get("estilo") or "Automático (escolher estética ideal para a música)").strip()
                formato = (dados.get("formato") or "16:9").strip()
                if formato not in FORMATOS_VIDEO:
                    formato = "16:9"
                num_cenas_raw = dados.get("num_cenas")
                num_cenas = int(num_cenas_raw) if str(num_cenas_raw or "").isdigit() and int(num_cenas_raw) > 0 else None
                instrucoes_extras = (dados.get("instrucoes_extras") or "").strip()

                # Personagens pré-definidos pelo usuário (com ou sem foto de referência)
                personagens_entrada = dados.get("personagens") or []
                personagens_para_gemini = []
                for idx_p, p_in in enumerate(personagens_entrada, start=1):
                    nome_p = str(p_in.get("nome") or "").strip()
                    if not nome_p:
                        continue
                    pid_p = slugify(p_in.get("id") or nome_p, max_len=24) or f"personagem_{idx_p}"
                    p_in["id"] = pid_p
                    personagens_para_gemini.append({
                        "id": pid_p,
                        "nome": nome_p,
                        "papel": str(p_in.get("papel") or "").strip(),
                        "descricao": str(p_in.get("descricao_visual") or p_in.get("papel") or "").strip(),
                        "tem_foto": bool(p_in.get("imagem_b64")),
                    })

                caminho_audio = _resolver_audio_web(musica_ref)
                contexto_aux = buscar_contexto_auxiliar(caminho_audio)

                director = GeminiClipeDirector(api_key=gemini_key, model=gemini_model)
                roteiro, modelo_usado = director.analisar_e_roteirizar(
                    caminho_audio=caminho_audio,
                    estilo_visual=estilo,
                    formato=formato,
                    num_cenas=num_cenas,
                    contexto_auxiliar=contexto_aux,
                    instrucoes_extras=instrucoes_extras,
                    personagens_definidos=personagens_para_gemini or None,
                )

                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                projeto_id = f"{slugify(caminho_audio.stem, max_len=36)}_{timestamp}"
                pasta_projeto = CLIPES_DIR / projeto_id
                pasta_projeto.mkdir(parents=True, exist_ok=True)

                # Normaliza elenco retornado pelo Gemini e vincula fotos pré-enviadas
                elenco = roteiro.setdefault("personagens", [])
                mapa_elenco = {}
                for idx_e, p in enumerate(elenco, start=1):
                    p["id"] = slugify(p.get("id") or p.get("nome") or f"personagem_{idx_e}", max_len=24)
                    mapa_elenco[p["id"]] = p

                for p_in in personagens_entrada:
                    nome_p = str(p_in.get("nome") or "").strip()
                    if not nome_p:
                        continue
                    pid_p = p_in["id"]
                    alvo = mapa_elenco.get(pid_p)
                    if not alvo:
                        alvo = {
                            "id": pid_p,
                            "nome": nome_p,
                            "papel": str(p_in.get("papel") or "Personagem").strip(),
                            "descricao_visual": str(p_in.get("descricao_visual") or "").strip(),
                        }
                        elenco.append(alvo)
                        mapa_elenco[pid_p] = alvo
                    else:
                        alvo["nome"] = nome_p
                        if p_in.get("papel"):
                            alvo["papel"] = str(p_in["papel"]).strip()
                        if p_in.get("descricao_visual"):
                            alvo["descricao_visual"] = str(p_in["descricao_visual"]).strip()

                    if p_in.get("imagem_b64"):
                        alvo["revisao"] = 1
                        alvo["imagem_referencia"] = _salvar_foto_personagem_b64(
                            pasta_projeto=pasta_projeto,
                            pers_id=pid_p,
                            imagem_b64=p_in["imagem_b64"],
                            filename=p_in.get("filename", "ref.png"),
                            revisao=1,
                        )

                roteiro["_metadados"] = {
                    "arquivo_audio": caminho_audio.name,
                    "caminho_audio_original": str(caminho_audio.resolve()),
                    "gerado_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                    "modelo_gemini": modelo_usado,
                    "modelo_imagem": (dados.get("foundry_model") or os.getenv("AZURE_FOUNDRY_FLUX_MODEL", "FLUX.2-pro")).strip(),
                    "formato": formato,
                    "estilo_solicitado": estilo,
                    "instrucoes_extras": instrucoes_extras,
                }

                # Garante numeração sequencial e lista de personagens normalizada por cena
                for idx, cena in enumerate(roteiro.get("cenas", []), start=1):
                    cena["numero"] = idx
                    p_cena = cena.get("personagens_na_cena") or []
                    cena["personagens_na_cena"] = [slugify(str(x), max_len=24) for x in p_cena if str(x).strip()]

                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=caminho_audio)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(projeto_id, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        # =====================================================================
        # ESTÚDIO DE CLIPE — ELENCO & IMAGENS DE REFERÊNCIA POR PERSONAGEM
        # =====================================================================
        if rota == "/api/clipe/personagem/salvar":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                elenco = roteiro.setdefault("personagens", [])

                pers_id = str(dados.get("id") or "").strip()
                nome = str(dados.get("nome") or "").strip()
                if not nome and not pers_id:
                    raise ValueError("Informe o nome do personagem.")

                alvo = next((p for p in elenco if p.get("id") == pers_id), None) if pers_id else None
                if not alvo:
                    base_id = slugify(pers_id or nome, max_len=24) or f"personagem_{len(elenco) + 1}"
                    novo_id = base_id
                    suf = 2
                    existentes = {p.get("id") for p in elenco}
                    while novo_id in existentes:
                        novo_id = f"{base_id}_{suf}"
                        suf += 1
                    alvo = {
                        "id": novo_id,
                        "nome": nome or novo_id,
                        "papel": str(dados.get("papel") or "Personagem").strip(),
                        "descricao_visual": str(dados.get("descricao_visual") or "").strip(),
                    }
                    elenco.append(alvo)
                else:
                    if nome:
                        alvo["nome"] = nome
                    if "papel" in dados and dados["papel"] is not None:
                        alvo["papel"] = str(dados["papel"]).strip()
                    if "descricao_visual" in dados and dados["descricao_visual"] is not None:
                        alvo["descricao_visual"] = str(dados["descricao_visual"]).strip()

                imagem_b64 = (dados.get("imagem_b64") or "").strip()
                if imagem_b64:
                    antiga = alvo.get("imagem_referencia")
                    if antiga and (pasta_projeto / antiga).is_file():
                        try:
                            (pasta_projeto / antiga).unlink()
                        except Exception:
                            pass
                    rev = int(alvo.get("revisao", 0)) + 1
                    alvo["revisao"] = rev
                    alvo["imagem_referencia"] = _salvar_foto_personagem_b64(
                        pasta_projeto=pasta_projeto,
                        pers_id=alvo["id"],
                        imagem_b64=imagem_b64,
                        filename=dados.get("filename", "ref.png"),
                        revisao=rev,
                    )

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, "personagem_id": alvo["id"], **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/personagem/remover-foto":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                pers_id = str(dados.get("id") or "").strip()
                alvo = next((p for p in roteiro.get("personagens", []) if p.get("id") == pers_id), None)
                if not alvo:
                    raise ValueError(f"Personagem '{pers_id}' não encontrado.")
                antiga = alvo.get("imagem_referencia")
                if antiga and (pasta_projeto / antiga).is_file():
                    (pasta_projeto / antiga).unlink()
                alvo["imagem_referencia"] = None

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/personagem/remover":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                pers_id = str(dados.get("id") or "").strip()
                elenco = roteiro.get("personagens", [])
                alvo = next((p for p in elenco if p.get("id") == pers_id), None)
                if not alvo:
                    raise ValueError(f"Personagem '{pers_id}' não encontrado.")
                antiga = alvo.get("imagem_referencia")
                if antiga and (pasta_projeto / antiga).is_file():
                    try:
                        (pasta_projeto / antiga).unlink()
                    except Exception:
                        pass
                roteiro["personagens"] = [p for p in elenco if p.get("id") != pers_id]
                for c in roteiro.get("cenas", []):
                    if pers_id in (c.get("personagens_na_cena") or []):
                        c["personagens_na_cena"] = [x for x in c["personagens_na_cena"] if x != pers_id]

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        # =====================================================================
        # ESTÚDIO DE CLIPE — PASSO 2: GERAR / CORRIGIR / REMOVER CENAS (FLUX.2-PRO)
        # =====================================================================
        if rota == "/api/clipe/gerar-imagem-cena":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                cena_num = int(dados.get("cena_numero", 0))
                cenas = roteiro.get("cenas", [])
                cena = next((c for c in cenas if int(c.get("numero", 0)) == cena_num), None)
                if not cena:
                    raise ValueError(f"Cena {cena_num} não encontrada no roteiro.")

                correcao = (dados.get("correcao") or "").strip()
                usar_gemini_correcao = bool(dados.get("usar_gemini_correcao", False))
                prompt_custom = (dados.get("prompt_custom") or "").strip()
                usar_ref = bool(dados.get("usar_referencia_consistencia", False))

                formato = (dados.get("formato") or roteiro.get("_metadados", {}).get("formato") or "16:9").strip()
                dim = FORMATOS_VIDEO.get(formato, FORMATOS_VIDEO["16:9"])

                # 1. Se o usuário pediu correção em linguagem natural, refina o prompt via Gemini (ou anexa direto)
                if prompt_custom:
                    cena["prompt_imagem_flux"] = prompt_custom

                if correcao:
                    gemini_key = (dados.get("gemini_api_key") or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
                    gemini_model = (dados.get("gemini_model") or "").strip() or os.getenv("GEMINI_MODEL", "gemini-4-neon").strip()
                    if usar_gemini_correcao and _chave_valida(gemini_key):
                        director = GeminiClipeDirector(api_key=gemini_key, model=gemini_model)
                        refinado = director.refinar_prompt_cena(
                            cena=cena,
                            correcao=correcao,
                            direcao_arte=roteiro.get("direcao_arte", {}),
                            formato=formato,
                        )
                        if refinado.get("prompt_imagem_flux"):
                            cena["prompt_imagem_flux"] = refinado["prompt_imagem_flux"]
                        if refinado.get("descricao_cena"):
                            cena["descricao_cena"] = refinado["descricao_cena"]
                        if refinado.get("prompt_video_ia"):
                            cena["prompt_video_ia"] = refinado["prompt_video_ia"]
                    else:
                        cena["prompt_imagem_flux"] = (
                            f"{cena.get('prompt_imagem_flux', '').strip()}. "
                            f"Important visual adjustment requested by director: {correcao}"
                        )
                    historico = cena.setdefault("historico_correcoes", [])
                    historico.append(correcao)

                prompt_final = (cena.get("prompt_imagem_flux") or "").strip()
                if not prompt_final:
                    raise ValueError("A cena não possui prompt de imagem definido.")

                # 2. Configura cliente Microsoft Foundry FLUX.2-pro
                endpoint = (
                    (dados.get("foundry_endpoint") or "").strip()
                    or os.getenv("AZURE_FOUNDRY_ENDPOINT", "").strip()
                    or os.getenv("AZURE_FOUNDRY_FLUX_ENDPOINT", "").strip()
                )
                api_key = (
                    (dados.get("foundry_api_key") or "").strip()
                    or os.getenv("AZURE_FOUNDRY_API_KEY", "").strip()
                    or os.getenv("AZURE_API_KEY", "").strip()
                )
                modelo_flux = (dados.get("foundry_model") or "").strip() or os.getenv("AZURE_FOUNDRY_FLUX_MODEL", "FLUX.2-pro").strip()
                api_version = (dados.get("foundry_api_version") or "").strip() or os.getenv("AZURE_FOUNDRY_API_VERSION", "preview").strip()
                output_fmt = os.getenv("AZURE_FOUNDRY_OUTPUT_FORMAT", "png").strip().lower() or "png"
                safety = int(os.getenv("AZURE_FOUNDRY_SAFETY_TOLERANCE", "2").strip() or "2")

                flux_client = MicrosoftFoundryFluxClient(
                    endpoint=endpoint,
                    api_key=api_key,
                    model=modelo_flux,
                    api_version=api_version,
                    output_format=output_fmt,
                    safety_tolerance=safety,
                )

                # Opcionalmente usa a primeira cena já gerada (diferente da atual) como âncora visual de estilo
                ref_estilo_b64 = None
                if usar_ref:
                    for outra in cenas:
                        if int(outra.get("numero", 0)) != cena_num and outra.get("imagem_gerada"):
                            arq_ref = pasta_projeto / outra["imagem_gerada"]
                            if arq_ref.is_file():
                                ref_estilo_b64 = base64.b64encode(arq_ref.read_bytes()).decode("utf-8")
                                break

                # Monta multi-referência por personagem (input_image, input_image_2, ..., input_image_8)
                prompt_envio, refs_b64, refs_info = montar_referencias_flux_para_cena(
                    roteiro=roteiro,
                    cena=cena,
                    pasta_projeto=pasta_projeto,
                    extra_style_ref_b64=ref_estilo_b64,
                )

                img_bytes, ext = flux_client.gerar_imagem(
                    prompt=prompt_envio,
                    width=dim["width"],
                    height=dim["height"],
                    input_images_b64=refs_b64 or None,
                )

                pasta_imagens = pasta_projeto / "imagens"
                pasta_imagens.mkdir(parents=True, exist_ok=True)

                with PROJETO_JSON_LOCK:
                    # Recarrega estado mais recente do disco para suportar geração paralela em lote sem sobrescrever outras cenas
                    _, _, roteiro_atual = _carregar_projeto_clipe(pid)
                    cena_atual = next(
                        (c for c in roteiro_atual.get("cenas", []) if int(c.get("numero", 0)) == cena_num),
                        None,
                    )
                    if not cena_atual:
                        raise ValueError(f"Cena {cena_num} não encontrada ao salvar imagem.")

                    for campo_sync in ("prompt_imagem_flux", "descricao_cena", "prompt_video_ia", "historico_correcoes"):
                        if campo_sync in cena:
                            cena_atual[campo_sync] = cena[campo_sync]

                    antiga = cena_atual.get("imagem_gerada")
                    if antiga and (pasta_projeto / antiga).is_file():
                        try:
                            (pasta_projeto / antiga).unlink()
                        except Exception:
                            pass

                    revisao = int(cena_atual.get("revisao", 0)) + 1
                    cena_atual["revisao"] = revisao
                    secao_slug = slugify(cena_atual.get("secao_musica", f"cena_{cena_num}"), max_len=24)
                    nome_img = f"cena_{cena_num:02d}_{secao_slug}_v{revisao}.{ext}"
                    (pasta_imagens / nome_img).write_bytes(img_bytes)

                    cena_atual["imagem_gerada"] = f"imagens/{nome_img}"
                    cena_atual["referencias_usadas"] = refs_info
                    cena_atual.pop("erro_imagem", None)
                    roteiro_atual.setdefault("_metadados", {})["modelo_imagem"] = modelo_flux

                    audio_orig = Path(roteiro_atual.get("_metadados", {}).get("caminho_audio_original", ""))
                    salvar_todos_artefatos(
                        roteiro_atual,
                        pasta_projeto,
                        caminho_audio=audio_orig if audio_orig.is_file() else None,
                    )
                    payload_resp = _enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro_atual)

                self._responder_json({
                    "sucesso": True,
                    "cena_numero": cena_num,
                    **payload_resp,
                })
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/remover-imagem":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                cena_num = int(dados.get("cena_numero", 0))
                cena = next((c for c in roteiro.get("cenas", []) if int(c.get("numero", 0)) == cena_num), None)
                if not cena:
                    raise ValueError(f"Cena {cena_num} não encontrada.")

                antiga = cena.get("imagem_gerada")
                if antiga and (pasta_projeto / antiga).is_file():
                    (pasta_projeto / antiga).unlink()

                cena["imagem_gerada"] = None
                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/remover-cena":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                cena_num = int(dados.get("cena_numero", 0))
                cenas = roteiro.get("cenas", [])
                alvo = next((c for c in cenas if int(c.get("numero", 0)) == cena_num), None)
                if not alvo:
                    raise ValueError(f"Cena {cena_num} não encontrada.")

                if alvo.get("imagem_gerada") and (pasta_projeto / alvo["imagem_gerada"]).is_file():
                    try:
                        (pasta_projeto / alvo["imagem_gerada"]).unlink()
                    except Exception:
                        pass

                novas_cenas = [c for c in cenas if int(c.get("numero", 0)) != cena_num]
                for idx, c in enumerate(novas_cenas, start=1):
                    c["numero"] = idx
                roteiro["cenas"] = novas_cenas

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/atualizar-cena":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                cena_num = int(dados.get("cena_numero", 0))
                cena = next((c for c in roteiro.get("cenas", []) if int(c.get("numero", 0)) == cena_num), None)
                if not cena:
                    raise ValueError(f"Cena {cena_num} não encontrada.")

                for campo in ("descricao_cena", "prompt_imagem_flux", "prompt_video_ia", "tempo_inicio", "tempo_fim", "trecho_letra"):
                    if campo in dados and dados[campo] is not None:
                        cena[campo] = str(dados[campo]).strip()

                if "personagens_na_cena" in dados and isinstance(dados["personagens_na_cena"], list):
                    cena["personagens_na_cena"] = [
                        slugify(str(x), max_len=24) for x in dados["personagens_na_cena"] if str(x).strip()
                    ]

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/dividir-cena":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                cena_num = int(dados.get("cena_numero", 0))
                cenas = roteiro.get("cenas", [])
                idx_alvo = next((i for i, c in enumerate(cenas) if int(c.get("numero", 0)) == cena_num), None)
                if idx_alvo is None:
                    raise ValueError(f"Cena {cena_num} não encontrada.")

                cena_orig = cenas[idx_alvo]
                t_ini = tempo_para_segundos(cena_orig.get("tempo_inicio", ""))
                t_fim = tempo_para_segundos(cena_orig.get("tempo_fim", ""))
                if t_fim <= t_ini + 1.0:
                    t_fim = t_ini + 8.0
                tempo_meio = segundos_para_tempo((t_ini + t_fim) / 2.0)

                gemini_key = (dados.get("gemini_api_key") or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
                gemini_model = (dados.get("gemini_model") or "").strip() or os.getenv("GEMINI_MODEL", "gemini-4-neon").strip()
                formato = (roteiro.get("_metadados", {}).get("formato") or "16:9").strip()

                director = GeminiClipeDirector(api_key=gemini_key, model=gemini_model)
                nova_cena = director.subdividir_cena(
                    cena=cena_orig,
                    direcao_arte=roteiro.get("direcao_arte", {}),
                    personagens=roteiro.get("personagens", []),
                    tempo_meio=tempo_meio,
                    formato=formato,
                )
                nova_cena["tempo_inicio"] = tempo_meio
                nova_cena["tempo_fim"] = cena_orig.get("tempo_fim") or segundos_para_tempo(t_fim)
                nova_cena["personagens_na_cena"] = [
                    slugify(str(x), max_len=24)
                    for x in (nova_cena.get("personagens_na_cena") or cena_orig.get("personagens_na_cena") or [])
                    if str(x).strip()
                ]
                cena_orig["tempo_fim"] = tempo_meio

                cenas.insert(idx_alvo + 1, nova_cena)
                for idx, c in enumerate(cenas, start=1):
                    c["numero"] = idx

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, "adicionadas": 1, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/expandir-cenas":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                cenas = roteiro.get("cenas", [])
                if not cenas:
                    raise ValueError("Este projeto ainda não possui cenas para expandir.")

                qtd = max(1, min(int(dados.get("qtd_adicional", 8)), 20))
                gemini_key = (dados.get("gemini_api_key") or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
                gemini_model = (dados.get("gemini_model") or "").strip() or os.getenv("GEMINI_MODEL", "gemini-4-neon").strip()
                formato = (roteiro.get("_metadados", {}).get("formato") or "16:9").strip()

                # Seleciona as N cenas mais longas para subdividir primeiro
                ranqueadas = []
                for idx, c in enumerate(cenas):
                    t_ini = tempo_para_segundos(c.get("tempo_inicio", ""))
                    t_fim = tempo_para_segundos(c.get("tempo_fim", ""))
                    dur = (t_fim - t_ini) if t_fim > t_ini else 10.0
                    ranqueadas.append((dur, idx))
                ranqueadas.sort(key=lambda par: (-par[0], par[1]))
                indices_escolhidos = sorted(idx for _, idx in ranqueadas[: min(qtd, len(cenas))])

                direcao_arte = roteiro.get("direcao_arte", {})
                personagens = roteiro.get("personagens", [])

                def _gerar_metade(idx_orig: int):
                    cena_orig = cenas[idx_orig]
                    t_ini = tempo_para_segundos(cena_orig.get("tempo_inicio", ""))
                    t_fim = tempo_para_segundos(cena_orig.get("tempo_fim", ""))
                    if t_fim <= t_ini + 1.0:
                        t_fim = t_ini + 8.0
                    t_meio = segundos_para_tempo((t_ini + t_fim) / 2.0)
                    director = GeminiClipeDirector(api_key=gemini_key, model=gemini_model)
                    nova = director.subdividir_cena(
                        cena=cena_orig,
                        direcao_arte=direcao_arte,
                        personagens=personagens,
                        tempo_meio=t_meio,
                        formato=formato,
                    )
                    nova["tempo_inicio"] = t_meio
                    nova["tempo_fim"] = cena_orig.get("tempo_fim") or segundos_para_tempo(t_fim)
                    nova["personagens_na_cena"] = [
                        slugify(str(x), max_len=24)
                        for x in (nova.get("personagens_na_cena") or cena_orig.get("personagens_na_cena") or [])
                        if str(x).strip()
                    ]
                    return idx_orig, t_meio, nova

                resultados = {}
                with ThreadPoolExecutor(max_workers=3) as pool:
                    for idx_orig, t_meio, nova in pool.map(_gerar_metade, indices_escolhidos):
                        resultados[idx_orig] = (t_meio, nova)

                # Insere de trás para frente para não deslocar os índices
                for idx_orig in reversed(indices_escolhidos):
                    t_meio, nova = resultados[idx_orig]
                    cenas[idx_orig]["tempo_fim"] = t_meio
                    cenas.insert(idx_orig + 1, nova)

                for idx, c in enumerate(cenas, start=1):
                    c["numero"] = idx

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({
                    "sucesso": True,
                    "adicionadas": len(indices_escolhidos),
                    **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro),
                })
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        # =====================================================================
        # ESTÚDIO DE CLIPE — PASSO 3: MONTAR / SALVAR VÍDEO FINAL DO CLIPE
        # =====================================================================
        if rota == "/api/clipe/montar-video":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                meta = roteiro.get("_metadados", {})
                audio_orig = Path(meta.get("caminho_audio_original", ""))
                if not audio_orig.is_file() and meta.get("arquivo_audio"):
                    audio_orig = _resolver_audio_web(meta["arquivo_audio"])

                formato = (dados.get("formato") or meta.get("formato") or "16:9").strip()
                ken_burns = bool(dados.get("ken_burns", True))

                destino_mp4 = montar_video_ffmpeg(
                    roteiro=roteiro,
                    pasta_projeto=pasta_projeto,
                    caminho_audio=audio_orig,
                    formato=formato,
                    efeito_ken_burns=ken_burns,
                )
                meta["video_final"] = destino_mp4.name
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        if rota == "/api/clipe/salvar-video":
            try:
                pid, pasta_projeto, roteiro = _carregar_projeto_clipe(dados.get("projeto_id", ""))
                video_b64 = dados.get("video_b64", "")
                ext = (dados.get("ext", "webm") or "webm").lower().strip(".")
                if ext not in ("mp4", "webm"):
                    ext = "webm"
                if not video_b64:
                    raise ValueError("Dados de vídeo vazios.")
                if "," in video_b64:
                    video_b64 = video_b64.split(",", 1)[1]

                nome_video = f"clipe_final.{ext}"
                (pasta_projeto / nome_video).write_bytes(base64.b64decode(video_b64))
                roteiro.setdefault("_metadados", {})["video_final"] = nome_video

                audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
                salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=audio_orig if audio_orig.is_file() else None)
                self._responder_json({"sucesso": True, **_enriquecer_projeto_para_ui(pid, pasta_projeto, roteiro)})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        # =====================================================================
        # ESTÚDIO MUSICAL — COMPOSITOR DE LETRAS & ARRANJOS (GEMINI 4 NEON)
        # =====================================================================
        if rota == "/api/compor-letra":
            try:
                gemini_key = (dados.get("gemini_api_key") or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
                if not _chave_valida(gemini_key):
                    self._responder_json({
                        "sucesso": False,
                        "erro": "Informe sua Gemini API Key no painel 🔑 Chaves & Tokens ou no .env (GEMINI_API_KEY).",
                    })
                    return

                tema = (dados.get("tema") or "").strip()
                estilo_ref = (dados.get("estilo") or "").strip()
                negative_tags = (dados.get("negative_tags") or "").strip()
                idioma = (dados.get("idioma") or "Português (Brasil)").strip()
                modelo_pref = (dados.get("gemini_model") or "").strip() or os.getenv("GEMINI_MODEL", "gemini-4-neon").strip()
                midia_b64 = (dados.get("midia_b64") or "").strip()
                midia_mime = (dados.get("midia_mime") or "").strip()

                if not tema and not midia_b64:
                    raise ValueError("Descreva a ideia/tema da música ou anexe uma foto/vídeo de inspiração.")

                prompt_comp = f"""Você é um Compositor Musical e Produtor de Estúdio premiado, trabalhando em conjunto com o motor de áudio Google Lyria 3 / Lyria 3 Pro.

PEDIDO DO USUÁRIO:
- Ideia / Tema / História: {tema or "Inspire-se profundamente na mídia anexada (foto/vídeo)"}
- Estilo / Referência atual (se houver): {estilo_ref or "Livre — escolha o gênero, andamento (BPM) e instrumentação ideais"}
- Estilos / Instrumentos a EVITAR estritamente: {negative_tags or "Nenhum especificado"}
- Idioma da letra: {idioma}

TAREFA:
1. Crie um TÍTULO marcante para a música.
2. Crie o campo `tags` em INGLÊS super detalhado para o **Google Lyria 3 / Lyria 3 Pro** (gênero, andamento exato em BPM, instrumentos específicos, timbre vocal, dinâmica emocional, qualidade de produção).
3. Componha uma LETRA completa, emocionante e pronta para estúdio usando tags estruturais claras (`[Intro]`, `[Verse 1]`, `[Pre-Chorus]`, `[Chorus]`, `[Verse 2]`, `[Bridge]`, `[Solo]` ou `[Instrumental Break]`, `[Outro]`).
4. Escreva um breve `arranjo_notas` (em português) explicando a dinâmica pensada para o Lyria 3 Pro.

Retorne EXCLUSIVAMENTE um JSON válido com estas chaves:
{{
  "titulo": "string",
  "tags": "string in English with genre, exact BPM, instruments, vocals and studio production cues for Lyria 3 Pro",
  "letra": "string com a letra completa estruturada com tags [Verse 1], [Chorus], etc.",
  "arranjo_notas": "string curta em português explicando o arranjo"
}}"""

                partes_req = []
                if midia_b64:
                    raw_b64 = midia_b64.split(",", 1)[1] if "," in midia_b64 else midia_b64
                    mime_uso = midia_mime or "image/jpeg"
                    if midia_b64.startswith("data:") and ";" in midia_b64:
                        mime_uso = midia_b64.split(";", 1)[0].replace("data:", "")
                    partes_req.append({"inlineData": {"mimeType": mime_uso, "data": raw_b64}})
                partes_req.append({"text": prompt_comp})

                payload_comp = {
                    "contents": [{"role": "user", "parts": partes_req}],
                    "generationConfig": {
                        "temperature": 0.85,
                        "maxOutputTokens": 8192,
                        "responseMimeType": "application/json",
                    },
                }
                headers_g = {"Content-Type": "application/json", "x-goog-api-key": gemini_key}
                ssl_ctx = criar_contexto_ssl()

                candidatos_mod = [modelo_pref] + [
                    m for m in ("gemini-4-neon", "gemini-3.8-flash", "gemini-3.5-flash") if m != modelo_pref
                ]
                ultimo_erro = None
                resultado_json = None
                modelo_usado = None

                for mod in candidatos_mod:
                    try:
                        url_g = f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent"
                        req_g = urllib.request.Request(
                            url_g,
                            data=json.dumps(payload_comp).encode("utf-8"),
                            headers=headers_g,
                            method="POST",
                        )
                        with urllib.request.urlopen(req_g, timeout=120, context=ssl_ctx) as resp:
                            corpo = json.loads(resp.read().decode("utf-8"))
                        partes_resp = (corpo.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                        txt = "".join(p.get("text", "") for p in partes_resp if "text" in p and not p.get("thought")).strip()
                        if txt:
                            resultado_json = GeminiClipeDirector._extrair_json(txt)
                            modelo_usado = mod
                            break
                    except urllib.error.HTTPError as he:
                        ultimo_erro = f"Gemini Erro {he.code} ({mod}): {he.read().decode('utf-8', errors='ignore')}"
                    except Exception as ex:
                        ultimo_erro = str(ex)

                if not resultado_json:
                    raise RuntimeError(ultimo_erro or "Falha ao compor letra com Gemini 4 Neon.")

                self._responder_json({
                    "sucesso": True,
                    "modelo_usado": modelo_usado,
                    "titulo": resultado_json.get("titulo", "Nova Canção"),
                    "tags": resultado_json.get("tags", ""),
                    "letra": resultado_json.get("letra", ""),
                    "arranjo_notas": resultado_json.get("arranjo_notas", ""),
                })
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)}, status=500)
            return

        # =====================================================================
        # ESTÚDIO MUSICAL — GERAÇÃO DE MÚSICAS (LYRIA 3 PRO / SUNO / FAL.AI)
        # =====================================================================
        if rota == "/api/gerar":
            titulo = dados.get("titulo", "Minha Música")
            tags = dados.get("tags", "acoustic pop")
            negative_tags = (dados.get("negative_tags") or "").strip()
            letra = dados.get("letra", "")
            motor = dados.get("motor", "google_lyria_pro")
            token_ui = dados.get("token", "").strip()
            midia_b64 = (dados.get("midia_b64") or "").strip()
            midia_mime = (dados.get("midia_mime") or "").strip()

            ssl_ctx = criar_contexto_ssl()

            # --- MOTOR GOOGLE LYRIA 3 / LYRIA 3 PRO / LYRIA 3.5 (Gemini API) ---
            if motor in ("google_lyria_pro", "google_lyria_35", "google_lyria_clip"):
                google_key = token_ui or os.getenv("GEMINI_API_KEY", "").strip()
                if not _chave_valida(google_key):
                    self._responder_json({
                        "sucesso": False,
                        "erro": "Informe sua Gemini API Key (Google AI Studio) no painel de Chaves & Tokens ou no .env (GEMINI_API_KEY).",
                    })
                    return

                if motor == "google_lyria_pro":
                    modelos_tentativa = ["lyria-3-pro-preview", "lyria-3.5"]
                elif motor == "google_lyria_35":
                    modelos_tentativa = ["lyria-3.5", "lyria-3-pro-preview"]
                else:
                    modelos_tentativa = ["lyria-3-clip-preview"]

                bloco_excluir = f"Exclude Styles / Strictly Avoid: {negative_tags}\n" if negative_tags else ""
                prompt_completo = (
                    f"Title: {titulo}\n"
                    f"Musical Style, BPM, Mood & Instrumentation: {tags}\n"
                    f"{bloco_excluir}\n"
                    f"Produce a studio-quality song following the structural tags, dynamics, rhythm, and singing the exact lyrics below:\n\n"
                    f"{letra}"
                )

                partes_lyria = []
                if midia_b64:
                    raw_b64 = midia_b64.split(",", 1)[1] if "," in midia_b64 else midia_b64
                    mime_uso = midia_mime or "image/jpeg"
                    if midia_b64.startswith("data:") and ";" in midia_b64:
                        mime_uso = midia_b64.split(";", 1)[0].replace("data:", "")
                    partes_lyria.append({"inlineData": {"mimeType": mime_uso, "data": raw_b64}})
                partes_lyria.append({"text": prompt_completo})

                payload_google = {
                    "contents": [{"role": "user", "parts": partes_lyria}]
                }
                headers_google = {
                    "Content-Type": "application/json",
                    "x-goog-api-key": google_key,
                }

                ultimo_erro_g = None
                resp_google = None
                modelo_usado = None

                for mod in modelos_tentativa:
                    try:
                        url_g = f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent"
                        req_g = urllib.request.Request(
                            url_g,
                            data=json.dumps(payload_google).encode("utf-8"),
                            headers=headers_google,
                            method="POST",
                        )
                        with urllib.request.urlopen(req_g, timeout=180, context=ssl_ctx) as resp:
                            resp_google = json.loads(resp.read().decode("utf-8"))
                            modelo_usado = mod
                            break
                    except urllib.error.HTTPError as he:
                        ultimo_erro_g = f"Google Erro {he.code} ({mod}): {he.read().decode('utf-8', errors='ignore')}"
                    except Exception as ex:
                        ultimo_erro_g = str(ex)

                if not resp_google:
                    self._responder_json({"sucesso": False, "erro": ultimo_erro_g or "Erro ao chamar Google Lyria API."})
                    return

                audio_b64 = None
                mime_type = "audio/mp3"
                texto_retorno = ""
                try:
                    parts = resp_google.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    for p in parts:
                        if "inlineData" in p:
                            audio_b64 = p["inlineData"].get("data")
                            mime_type = p["inlineData"].get("mimeType", "audio/mp3")
                        elif "text" in p:
                            texto_retorno += p["text"]
                except Exception as ex_parse:
                    self._responder_json({"sucesso": False, "erro": f"Erro ao ler resposta do Lyria: {ex_parse}", "raw": resp_google})
                    return

                if not audio_b64:
                    self._responder_json({"sucesso": False, "erro": f"O modelo {modelo_usado} não retornou áudio. Resposta: {texto_retorno or json.dumps(resp_google)}"})
                    return

                ext = "wav" if "wav" in mime_type.lower() else "mp3"
                nome_limpo = "".join(c for c in titulo if c.isalnum() or c in (" ", "_")).rstrip().replace(" ", "_") or "Musica_Lyria"
                timestamp = int(time.time())
                nome_arquivo = f"{nome_limpo}_Lyria_{timestamp}.{ext}"
                caminho_audio = OUTPUT_DIR / nome_arquivo
                caminho_audio.write_bytes(base64.b64decode(audio_b64))

                caminho_meta = OUTPUT_DIR / f"{nome_limpo}_Lyria_{timestamp}.json"
                caminho_meta.write_text(
                    json.dumps({
                        "title": titulo,
                        "tags": tags,
                        "negative_tags": negative_tags,
                        "lyrics": letra,
                        "motor": f"Google ({modelo_usado})",
                        "arquivo": f"/outputs/{nome_arquivo}",
                    }, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

                self._responder_json({
                    "sucesso": True,
                    "motor": f"Google ({modelo_usado})",
                    "audio_url_direto": f"/outputs/{nome_arquivo}",
                    "arquivo_nome": nome_arquivo,
                })
                return

            # --- MOTOR FAL.AI (MiniMax Music v2.6) ---
            if motor == "fal_minimax":
                if not token_ui:
                    self._responder_json({"sucesso": False, "erro": "Informe o seu Token da Fal.ai no campo de Chaves & Tokens."})
                    return

                headers_fal = {
                    "Authorization": f"Key {token_ui}",
                    "Content-Type": "application/json",
                    "User-Agent": "Mozilla/5.0",
                }
                try:
                    req = urllib.request.Request(
                        "https://queue.fal.run/fal-ai/minimax-music/v2.6",
                        data=json.dumps({"prompt": tags, "lyrics": letra}).encode("utf-8"),
                        headers=headers_fal,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=60, context=ssl_ctx) as resp:
                        resp_data = json.loads(resp.read().decode("utf-8"))
                    self._responder_json({"sucesso": True, "motor": motor, "resultado": resp_data})
                except urllib.error.HTTPError as he:
                    self._responder_json({"sucesso": False, "erro": f"Fal.ai Erro {he.code}: {he.read().decode('utf-8', errors='ignore')}"})
                except Exception as e:
                    self._responder_json({"sucesso": False, "erro": str(e)})
                return

            # --- MOTOR FAL.AI (ACE-Step Open Source) ---
            if motor == "fal_acestep":
                if not token_ui:
                    self._responder_json({"sucesso": False, "erro": "Informe o seu Token da Fal.ai no campo de Chaves & Tokens."})
                    return

                headers_fal = {
                    "Authorization": f"Key {token_ui}",
                    "Content-Type": "application/json",
                    "User-Agent": "Mozilla/5.0",
                }
                try:
                    req = urllib.request.Request(
                        "https://queue.fal.run/fal-ai/ace-step/prompt-to-audio",
                        data=json.dumps({"prompt": tags, "lyrics": letra, "instrumental": False}).encode("utf-8"),
                        headers=headers_fal,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=60, context=ssl_ctx) as resp:
                        resp_data = json.loads(resp.read().decode("utf-8"))
                    self._responder_json({"sucesso": True, "motor": motor, "resultado": resp_data})
                except urllib.error.HTTPError as he:
                    self._responder_json({"sucesso": False, "erro": f"Fal.ai Erro {he.code}: {he.read().decode('utf-8', errors='ignore')}"})
                except Exception as e:
                    self._responder_json({"sucesso": False, "erro": str(e)})
                return

            # --- MOTOR AIMUSICAPI (Suno AI) ---
            api_key = token_ui or os.getenv("AI_MUSIC_API_KEY", "").strip()
            if not _chave_valida(api_key):
                nome_limpo = "".join(c for c in titulo if c.isalnum() or c in (" ", "_")).rstrip()
                caminho_salvo = OUTPUT_DIR / f"{nome_limpo.replace(' ', '_')}_rascunho.txt"
                caminho_salvo.write_text(f"TÍTULO: {titulo}\nESTILO / TAGS: {tags}\n\nLETRA:\n{letra}", encoding="utf-8")
                self._responder_json({
                    "sucesso": False,
                    "modo": "rascunho",
                    "mensagem": "Chave de API não configurada. O rascunho foi salvo!",
                    "arquivo_salvo": str(caminho_salvo.name),
                })
                return

            headers_api = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json",
            }
            payload = {
                "prompt": letra,
                "tags": tags,
                "title": titulo,
                "custom_mode": True,
                "make_instrumental": False,
                "mv": "chirp-v3-5",
            }
            if negative_tags:
                payload["negative_tags"] = negative_tags

            try:
                req = urllib.request.Request(
                    "https://api.aimusicapi.ai/api/v1/sonic/create",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers_api,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=60, context=ssl_ctx) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8"))

                if isinstance(resp_data, dict) and "redirect" in resp_data:
                    req_red = urllib.request.Request(
                        resp_data["redirect"],
                        data=json.dumps(payload).encode("utf-8"),
                        headers=headers_api,
                        method="POST",
                    )
                    with urllib.request.urlopen(req_red, timeout=60, context=ssl_ctx) as resp_red:
                        resp_data = json.loads(resp_red.read().decode("utf-8"))

                self._responder_json({"sucesso": True, "motor": motor, "resultado": resp_data})
            except urllib.error.HTTPError as he:
                detalhe_err = he.read().decode("utf-8", errors="ignore")
                if he.code == 402:
                    detalhe_err = (
                        f"Sem créditos suficientes na AIMusicAPI (Erro 402: {detalhe_err}). "
                        "Dica: troque o motor acima para Google Lyria 3 Pro / Lyria 3 Clip (usa sua GEMINI_API_KEY)."
                    )
                self._responder_json({"sucesso": False, "erro": f"Erro {he.code}: {detalhe_err}"})
            except Exception as e:
                self._responder_json({"sucesso": False, "erro": str(e)})
            return

        self._responder_json({"sucesso": False, "erro": f"Rota não encontrada: {rota}"}, status=404)


def iniciar_servidor():
    os.chdir(BASE_DIR)
    endereco = ("", PORT)
    servidor = ThreadingHTTPServer(endereco, MusicHandler)
    print("=" * 70)
    print("🎵🎬 ESTÚDIO DE CRIAÇÃO MUSICAL & VIDEOCLIPES IA INICIADO!")
    print(f"👉 Abra no seu navegador: http://localhost:{PORT}")
    print("=" * 70)
    print("Pressione Ctrl+C para encerrar o servidor.")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")


if __name__ == "__main__":
    iniciar_servidor()
