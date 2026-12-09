"""
Diretor de Clipe Musical com IA (Gemini + Microsoft Foundry FLUX.2-pro)
-----------------------------------------------------------------------
Lê um arquivo de música em um diretório local, analisa áudio, letra, ritmo,
emoção e narrativa com a API do Google Gemini, gera um roteiro completo de
cenas (storyboard) com prompts otimizados para imagem e vídeo IA, e gera os
keyframes visuais conectando no modelo FLUX.2-pro do Microsoft Foundry.

Uso interativo:
    python gerador_clipe.py

Uso via linha de comando:
    python gerador_clipe.py --musica "Nossa_Historia_Versao_1.mp3" --dir outputs
    python gerador_clipe.py --musica "minha_faixa.mp3" --formato 16:9 --cenas 8
    python gerador_clipe.py --musica "minha_faixa.mp3" --somente-roteiro
    python gerador_clipe.py --de-roteiro outputs/clipes/.../roteiro_clipe.json
"""

import argparse
import base64
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from dotenv import load_dotenv

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.progress import Progress, SpinnerColumn, TextColumn
    from rich.table import Table
    from rich.text import Text

    RICH_DISPONIVEL = True
    console = Console()
except ImportError:
    RICH_DISPONIVEL = False
    console = None


# =============================================================================
# CONSTANTES E CONFIGURAÇÕES PADRÃO
# =============================================================================

DIR_MUSICAS_PADRAO = Path("musicas_clipe")
DIR_OUTPUTS_AUDIO = Path("outputs")
DIR_SAIDA_CLIPES = Path("outputs") / "clipes"

EXTENSOES_AUDIO = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".webm"}

MIME_AUDIO_MAP = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".webm": "audio/webm",
}

FORMATOS_VIDEO = {
    "16:9": {
        "nome": "Widescreen 16:9 (YouTube / Clipe Cinematográfico)",
        "width": 1344,
        "height": 768,
    },
    "9:16": {
        "nome": "Vertical 9:16 (Reels / TikTok / YouTube Shorts)",
        "width": 768,
        "height": 1344,
    },
    "1:1": {
        "nome": "Quadrado 1:1 (Feed / Capa Animada)",
        "width": 1024,
        "height": 1024,
    },
}

ESTILOS_VISUAIS = {
    "1": "Automático (deixar o Gemini escolher a estética ideal para a música)",
    "2": "Cinematográfico Realista (filme 35mm, lentes anamórficas, iluminação dramática)",
    "3": "Cyberpunk / Neon Retrofuturista (chuva, luzes neon, atmosfera noturna)",
    "4": "Anime Cinematográfico (estilo Makoto Shinkai, cores vibrantes, luz volumétrica)",
    "5": "Vintage / Nostálgico Anos 80-90 (filme Kodak Portra, granulação suave, tons quentes)",
    "6": "Surrealista / Poético / Onírico (metáforas visuais, fotografia artística)",
    "7": "Performance Musical + Narrativa (banda/artista no palco alternando com história)",
}

GEMINI_API_BASE = "https://generativelanguage.googleapis.com"
GEMINI_MODELOS_FALLBACK = [
    "gemini-4-neon",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-3.5-flash-lite",
]


# =============================================================================
# UTILITÁRIOS DE INTERFACE E ARQUIVOS
# =============================================================================


def imprimir_titulo(texto: str, subtitulo: str = "") -> None:
    if RICH_DISPONIVEL:
        corpo = f"[bold cyan]{texto}[/bold cyan]"
        if subtitulo:
            corpo += f"\n[dim]{subtitulo}[/dim]"
        console.print(Panel(corpo, border_style="magenta", expand=False))
    else:
        print("=" * 72)
        print(f"  {texto}")
        if subtitulo:
            print(f"  {subtitulo}")
        print("=" * 72)


def imprimir_info(msg: str) -> None:
    if RICH_DISPONIVEL:
        console.print(f"[cyan]ℹ[/cyan] {msg}")
    else:
        print(f"[INFO] {msg}")


def imprimir_sucesso(msg: str) -> None:
    if RICH_DISPONIVEL:
        console.print(f"[bold green]✔[/bold green] {msg}")
    else:
        print(f"[OK] {msg}")


def imprimir_aviso(msg: str) -> None:
    if RICH_DISPONIVEL:
        console.print(f"[bold yellow]⚠[/bold yellow] {msg}")
    else:
        print(f"[AVISO] {msg}")


def imprimir_erro(msg: str) -> None:
    if RICH_DISPONIVEL:
        console.print(f"[bold red]✖[/bold red] {msg}")
    else:
        print(f"[ERRO] {msg}", file=sys.stderr)


def slugify(texto: str, max_len: int = 40) -> str:
    texto = texto.strip().lower()
    substituicoes = {
        "á": "a", "à": "a", "ã": "a", "â": "a",
        "é": "e", "ê": "e", "í": "i",
        "ó": "o", "ô": "o", "õ": "o",
        "ú": "u", "ü": "u", "ç": "c",
    }
    for orig, dest in substituicoes.items():
        texto = texto.replace(orig, dest)
    texto = re.sub(r"[^a-z0-9]+", "_", texto).strip("_")
    return (texto or "cena")[:max_len]


def formatar_tamanho(num_bytes: int) -> str:
    for unidade in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024:
            return f"{num_bytes:.1f} {unidade}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


def detectar_mime_audio(caminho: Path) -> str:
    ext = caminho.suffix.lower()
    if ext in MIME_AUDIO_MAP:
        return MIME_AUDIO_MAP[ext]
    mime, _ = mimetypes.guess_type(str(caminho))
    return mime or "audio/mpeg"


def listar_musicas_em_diretorios(diretorios: List[Path]) -> List[Path]:
    encontradas: List[Path] = []
    vistos = set()
    for d in diretorios:
        if not d.exists() or not d.is_dir():
            continue
        for arq in sorted(d.iterdir(), key=lambda p: p.name.lower()):
            if arq.is_file() and arq.suffix.lower() in EXTENSOES_AUDIO:
                chave = str(arq.resolve())
                if chave not in vistos:
                    vistos.add(chave)
                    encontradas.append(arq)
    return encontradas


def buscar_contexto_auxiliar(caminho_audio: Path) -> str:
    """
    Se houver um arquivo .txt de letra ou .json de metadados ao lado da música
    (como os salvos pelo Estúdio Musical), lê como contexto complementar.
    """
    partes: List[str] = []
    stem = caminho_audio.stem
    pasta = caminho_audio.parent

    candidatos_json = [pasta / f"{stem}.json"]
    for arq_json in candidatos_json:
        if arq_json.exists():
            try:
                dados = json.loads(arq_json.read_text(encoding="utf-8"))
                titulo = dados.get("title") or dados.get("titulo")
                tags = dados.get("tags")
                letra = dados.get("lyrics") or dados.get("letra")
                if titulo or tags or letra:
                    partes.append(
                        f"Metadados locais encontrados ({arq_json.name}):\n"
                        f"- Título: {titulo or 'N/A'}\n"
                        f"- Tags musicais: {tags or 'N/A'}\n"
                        f"- Letra de referência: {letra or 'N/A'}"
                    )
            except Exception:
                pass

    candidatos_txt = [pasta / f"{stem}.txt", pasta / f"{stem}_Letra.txt"]
    # Também verifica prefixo comum (ex.: Nossa_Historia_Versao_1.mp3 -> Nossa_Historia_Letra.txt)
    prefixo = stem.split("_Versao")[0].split("_Lyria")[0]
    if prefixo and prefixo != stem:
        candidatos_txt.append(pasta / f"{prefixo}_Letra.txt")
        candidatos_txt.append(pasta / f"{prefixo}.txt")

    vistos = set()
    for arq_txt in candidatos_txt:
        if arq_txt.exists() and str(arq_txt.resolve()) not in vistos:
            vistos.add(str(arq_txt.resolve()))
            try:
                conteudo = arq_txt.read_text(encoding="utf-8").strip()
                if conteudo:
                    partes.append(f"Letra auxiliar encontrada em {arq_txt.name}:\n{conteudo}")
            except Exception:
                pass

    return "\n\n".join(partes)


def resolver_caminho_musica(nome_ou_caminho: str, diretorio_base: Path) -> Path:
    """Resolve um caminho direto ou procura pelo nome dentro do diretório informado e em outputs/."""
    p = Path(nome_ou_caminho)
    if p.is_file():
        return p.resolve()

    for pasta in [diretorio_base, DIR_MUSICAS_PADRAO, DIR_OUTPUTS_AUDIO, Path(".")]:
        candidato = pasta / nome_ou_caminho
        if candidato.is_file():
            return candidato.resolve()
        # Busca case-insensitive ou por trecho do nome
        if pasta.exists() and pasta.is_dir():
            alvo = nome_ou_caminho.lower()
            for arq in pasta.iterdir():
                if arq.is_file() and arq.suffix.lower() in EXTENSOES_AUDIO:
                    if arq.name.lower() == alvo or arq.stem.lower() == alvo:
                        return arq.resolve()

    raise FileNotFoundError(
        f"Música '{nome_ou_caminho}' não encontrada em '{diretorio_base}', "
        f"'{DIR_MUSICAS_PADRAO}' ou '{DIR_OUTPUTS_AUDIO}'."
    )


# =============================================================================
# CONFIGURAÇÃO (.ENV)
# =============================================================================


def carregar_configuracoes() -> Dict[str, str]:
    load_dotenv(override=False)
    return {
        "gemini_api_key": os.getenv("GEMINI_API_KEY", "").strip(),
        "gemini_model": os.getenv("GEMINI_MODEL", "gemini-4-neon").strip() or "gemini-4-neon",
        "foundry_endpoint": (
            os.getenv("AZURE_FOUNDRY_ENDPOINT", "").strip()
            or os.getenv("AZURE_FOUNDRY_FLUX_ENDPOINT", "").strip()
            or os.getenv("AZURE_ENDPOINT", "").strip()
        ),
        "foundry_api_key": (
            os.getenv("AZURE_FOUNDRY_API_KEY", "").strip()
            or os.getenv("AZURE_API_KEY", "").strip()
        ),
        "foundry_model": os.getenv("AZURE_FOUNDRY_FLUX_MODEL", "FLUX.2-pro").strip() or "FLUX.2-pro",
        "foundry_api_version": os.getenv("AZURE_FOUNDRY_API_VERSION", "preview").strip() or "preview",
        "foundry_output_format": os.getenv("AZURE_FOUNDRY_OUTPUT_FORMAT", "png").strip().lower() or "png",
        "foundry_safety_tolerance": os.getenv("AZURE_FOUNDRY_SAFETY_TOLERANCE", "2").strip() or "2",
    }


# =============================================================================
# CLIENTE GOOGLE GEMINI (ÁUDIO MULTIMODAL -> ROTEIRO + PROMPTS)
# =============================================================================


class GeminiClipeDirector:
    """
    Usa a API REST do Google Gemini (File API + generateContent) para ouvir o
    arquivo de áudio completo, compreender letra, emoção e dinâmica musical, e
    retornar um roteiro cinematográfico estruturado em JSON.
    """

    def __init__(self, api_key: str, model: str = "gemini-4-neon"):
        if not api_key or api_key == "sua_chave_gemini_aqui":
            raise ValueError(
                "GEMINI_API_KEY não configurada. Defina sua chave do Google AI Studio no arquivo .env."
            )
        self.api_key = api_key
        self.model = model
        self.session = requests.Session()
        self.session.headers.update({"x-goog-api-key": self.api_key})

    def upload_audio(self, caminho_audio: Path) -> Dict[str, Any]:
        """Faz upload resumível do áudio para a Gemini File API (suporta arquivos grandes)."""
        mime_type = detectar_mime_audio(caminho_audio)
        tamanho = caminho_audio.stat().st_size

        # Etapa 1: iniciar sessão resumível
        start_url = f"{GEMINI_API_BASE}/upload/v1beta/files"
        start_headers = {
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(tamanho),
            "X-Goog-Upload-Header-Content-Type": mime_type,
            "Content-Type": "application/json",
        }
        meta_payload = {"file": {"display_name": caminho_audio.name}}
        resp_start = self.session.post(start_url, headers=start_headers, json=meta_payload, timeout=60)
        if not resp_start.ok:
            raise RuntimeError(
                f"Falha ao iniciar upload na Gemini File API ({resp_start.status_code}): {resp_start.text}"
            )

        upload_url = resp_start.headers.get("x-goog-upload-url") or resp_start.headers.get("X-Goog-Upload-URL")
        if not upload_url:
            raise RuntimeError("Gemini File API não retornou o cabeçalho X-Goog-Upload-URL.")

        # Etapa 2: enviar bytes do áudio
        upload_headers = {
            "Content-Length": str(tamanho),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        }
        with open(caminho_audio, "rb") as f:
            audio_bytes = f.read()

        resp_upload = self.session.post(upload_url, headers=upload_headers, data=audio_bytes, timeout=180)
        if not resp_upload.ok:
            raise RuntimeError(
                f"Falha ao enviar áudio para Gemini File API ({resp_upload.status_code}): {resp_upload.text}"
            )

        dados = resp_upload.json()
        file_info = dados.get("file", dados)
        file_name = file_info.get("name")

        # Etapa 3: aguardar processamento caso venha como PROCESSING
        if file_name and file_info.get("state") == "PROCESSING":
            for _ in range(30):
                time.sleep(2)
                check = self.session.get(f"{GEMINI_API_BASE}/v1beta/{file_name}", timeout=30)
                if check.ok:
                    file_info = check.json()
                    estado = file_info.get("state")
                    if estado == "ACTIVE":
                        break
                    if estado == "FAILED":
                        raise RuntimeError(f"Processamento do áudio falhou no Gemini: {file_info}")

        return file_info

    def deletar_arquivo_remoto(self, file_name: str) -> None:
        if not file_name:
            return
        try:
            self.session.delete(f"{GEMINI_API_BASE}/v1beta/{file_name}", timeout=30)
        except Exception:
            pass

    def _montar_prompt_diretor(
        self,
        nome_arquivo: str,
        estilo_visual: str,
        formato: str,
        num_cenas: Optional[int],
        contexto_auxiliar: str,
        instrucoes_extras: str = "",
        personagens_definidos: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        instrucao_cenas = (
            f"Divida o clipe em EXATAMENTE {num_cenas} cenas bem distribuídas do início ao fim da música, variando enquadramentos e ângulos de câmera para manter ritmo dinâmico de videoclipe profissional."
            if num_cenas
            else "Divida o clipe entre 24 e 36 cenas bem distribuídas cobrindo toda a duração da música (média de 1 corte/cena nova a cada 5 a 8 segundos — cortes ainda mais ágeis nos refrões e solos, e planos um pouco mais contemplativos na intro e no outro). Varie bastante os planos (plano aberto, médio, close-up, detalhe, contra-plongée, plano sequência) para o videoclipe ficar visualmente rico e nunca monótono."
        )

        bloco_auxiliar = ""
        if contexto_auxiliar:
            bloco_auxiliar = (
                "\n\nCONTEXTO AUXILIAR LOCAL (use apenas como apoio, priorizando SEMPRE o que você realmente ouve no áudio):\n"
                f"{contexto_auxiliar}\n"
            )

        bloco_extras = ""
        if instrucoes_extras and instrucoes_extras.strip():
            bloco_extras = f"\n- Instruções criativas adicionais do diretor/usuário: {instrucoes_extras.strip()}"

        bloco_personagens = ""
        if personagens_definidos:
            itens = []
            for p in personagens_definidos:
                pid = p.get("id") or slugify(p.get("nome", "personagem"), max_len=24)
                nome = p.get("nome", "Personagem")
                desc = p.get("descricao") or p.get("papel") or ""
                tem_foto = " (possui imagem de referência facial)" if p.get("tem_foto") else ""
                itens.append(f"  * id='{pid}' | nome='{nome}'{tem_foto} | detalhes: {desc}")
            bloco_personagens = (
                "\n\nPERSONAGENS DEFINIDOS PELO USUÁRIO (OBRIGATÓRIO usar exatamente estes IDs e nomes no elenco e em `personagens_na_cena`):\n"
                + "\n".join(itens)
                + "\n"
            )

        return f"""Você é um Diretor de Videoclipes premiado, Diretor de Fotografia e Especialista em Engenharia de Prompt para modelos de imagem (Black Forest Labs FLUX.2-pro) e modelos de vídeo generativo (Google Veo 3, Sora, Runway Gen-4, Kling).

OUÇA ATENTAMENTE todo o arquivo de áudio enviado ("{nome_arquivo}").
Analise a letra cantada, a melodia, o ritmo/BPM, os instrumentos, as viradas de dinâmica (calmaria, crescente, explosão do refrão, solo, fade-out) e a carga emocional da música.
{bloco_auxiliar}{bloco_personagens}
PREFERÊNCIAS DO PROJETO:
- Estilo visual desejado: {estilo_visual}
- Formato / Proporção de tela: {formato}
- Quantidade de cenas: {instrucao_cenas}{bloco_extras}

REGRAS CRÍTICAS DE QUALIDADE:
1. Toda a análise, direção de arte e descrição do roteiro devem estar em PORTUGUÊS (Brasil).
2. Os campos `guia_consistencia_personagens`, `prompt_imagem_flux` e `prompt_video_ia` devem estar em INGLÊS cinematográfico de altíssima precisão, pois tanto o FLUX.2-pro quanto os modelos de vídeo performam muito melhor em inglês.
3. ELENCO E CONSISTÊNCIA POR PERSONAGEM:
   - Liste todos os personagens recorrentes do clipe no campo `personagens` (se o usuário já definiu personagens acima, preserve EXATAMENTE seus `id`s e `nome`s!).
   - Em CADA cena, preencha `personagens_na_cena` com a lista de `id`s dos personagens que realmente aparecem naquela cena (use lista vazia `[]` apenas para cenas puramente de paisagem/objeto sem pessoas).
   - No `prompt_imagem_flux`, mencione explicitamente os personagens que aparecem pelo NOME (para alinhar com as imagens de referência que serão enviadas ao FLUX.2-pro).
4. PROMPT PARA FLUX.2-PRO (`prompt_imagem_flux`):
   - Escreva em linguagem fotográfica/cinematográfica natural e rica (sem listas de palavras-chave genéricas como "masterpiece, 8k, trending on artstation").
   - Descreva claramente: sujeito e expressão, ação congelada no frame-chave, cenário detalhado, enquadramento/lente (ex.: "35mm anamorphic lens, shallow depth of field"), iluminação, paleta de cores e atmosfera.
   - Mencione o enquadramento adequado à proporção {formato} e NÃO peça textos, legendas ou marcas d'água na imagem.
5. PROMPT PARA VÍDEO IA (`prompt_video_ia`):
   - Descreva o movimento contínuo a partir da imagem-chave: movimento de câmera (dolly-in, pan, handheld, drone pull-back), ação dos personagens, dinâmica física (vento, chuva, luzes piscando, poeira iluminada), ritmo de edição sincronizado com a batida da música e transição final.

Retorne EXCLUSIVAMENTE um JSON válido (sem markdown, sem texto fora do JSON) seguindo EXATAMENTE esta estrutura:
{{
  "analise_musical": {{
    "titulo_sugerido": "string",
    "genero_estilo": "string",
    "bpm_estimado": "string (ex: ~122 BPM)",
    "duracao_estimada": "string (ex: 03:56)",
    "idioma": "string",
    "clima_emocional": "string (arco emocional completo da faixa)",
    "instrumentos_destaque": ["string"],
    "transcricao_letra": "string (letra completa ouvida no áudio com marcadores de seção como [Verse 1], [Chorus], etc.)",
    "resumo_narrativo": "string (interpretação profunda da história, simbolismos e mensagem da música)"
  }},
  "direcao_arte": {{
    "conceito_clipe": "string (conceito criativo e narrativa visual do clipe)",
    "estilo_visual": "string (estética cinematográfica definida)",
    "paleta_cores": ["string (ex: Azul noturno profundo #0B192C)", "string"],
    "ambiente_principal": "string",
    "guia_consistencia_personagens": "string in English describing recurring protagonist(s), wardrobe, visual identity, film stock and lighting rules"
  }},
  "personagens": [
    {{
      "id": "string (identificador curto sem espaços, ex: protagonista_1)",
      "nome": "string (nome ou papel do personagem, ex: Lucas)",
      "papel": "string (papel na história em português)",
      "descricao_visual": "string in English describing wardrobe and visual presence"
    }}
  ],
  "cenas": [
    {{
      "numero": 1,
      "secao_musica": "string (ex: Intro, Verso 1, Refrão 1, Ponte, Solo, Outro)",
      "tempo_inicio": "MM:SS",
      "tempo_fim": "MM:SS",
      "trecho_letra": "string (trecho cantado nesta cena ou [Instrumental])",
      "emocao_ritmo": "string (intensidade musical e emoção do momento)",
      "personagens_na_cena": ["protagonista_1"],
      "descricao_cena": "string (roteiro detalhado da cena em português)",
      "enquadramento_camera": "string (plano e movimento de câmera em português)",
      "iluminacao_cores": "string (iluminação e atmosfera visual em português)",
      "transicao": "string (tipo de corte/transição para a próxima cena)",
      "prompt_imagem_flux": "string in English optimized for Black Forest Labs FLUX.2-pro keyframe generation",
      "prompt_video_ia": "string in English optimized for AI video generation (Veo / Sora / Runway / Kling) with motion and camera cues"
    }}
  ]
}}"""

    @staticmethod
    def _extrair_json(texto: str) -> Dict[str, Any]:
        texto = texto.strip()
        # Remove blocos ```json ... ``` se o modelo incluir
        match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", texto, flags=re.DOTALL)
        if match:
            texto = match.group(1)
        else:
            inicio = texto.find("{")
            fim = texto.rfind("}")
            if inicio != -1 and fim != -1 and fim > inicio:
                texto = texto[inicio : fim + 1]
        return json.loads(texto)

    def analisar_e_roteirizar(
        self,
        caminho_audio: Path,
        estilo_visual: str,
        formato: str,
        num_cenas: Optional[int] = None,
        contexto_auxiliar: str = "",
        instrucoes_extras: str = "",
        personagens_definidos: Optional[List[Dict[str, str]]] = None,
    ) -> Tuple[Dict[str, Any], str]:
        """Faz upload do áudio, chama o Gemini e retorna (roteiro_dict, modelo_usado)."""
        file_info = self.upload_audio(caminho_audio)
        file_uri = file_info.get("uri")
        file_name = file_info.get("name", "")
        mime_type = file_info.get("mimeType") or detectar_mime_audio(caminho_audio)

        if not file_uri:
            raise RuntimeError(f"Resposta inesperada do upload Gemini: {file_info}")

        prompt = self._montar_prompt_diretor(
            nome_arquivo=caminho_audio.name,
            estilo_visual=estilo_visual,
            formato=formato,
            num_cenas=num_cenas,
            contexto_auxiliar=contexto_auxiliar,
            instrucoes_extras=instrucoes_extras,
            personagens_definidos=personagens_definidos,
        )

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "file_data": {
                                "mime_type": mime_type,
                                "file_uri": file_uri,
                            }
                        },
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 65536,
                "responseMimeType": "application/json",
            },
        }

        modelos_tentativa = [self.model] + [m for m in GEMINI_MODELOS_FALLBACK if m != self.model]
        ultimo_erro = None

        try:
            for modelo in modelos_tentativa:
                url = f"{GEMINI_API_BASE}/v1beta/models/{modelo}:generateContent"
                resp = self.session.post(url, json=payload, timeout=240)
                if resp.status_code == 404:
                    ultimo_erro = f"Modelo {modelo} indisponível (404): {resp.text}"
                    continue
                if not resp.ok:
                    ultimo_erro = f"Erro Gemini ({resp.status_code} - {modelo}): {resp.text}"
                    if resp.status_code in (429, 500, 503):
                        continue
                    raise RuntimeError(ultimo_erro)

                corpo = resp.json()
                candidatos = corpo.get("candidates") or []
                if not candidatos:
                    raise RuntimeError(f"Gemini não retornou candidatos: {corpo}")

                partes = candidatos[0].get("content", {}).get("parts", [])
                texto_final = "".join(
                    p.get("text", "") for p in partes if "text" in p and not p.get("thought")
                ).strip()
                if not texto_final:
                    raise RuntimeError(f"Gemini retornou resposta vazia: {corpo}")

                roteiro = self._extrair_json(texto_final)
                return roteiro, modelo

            raise RuntimeError(ultimo_erro or "Não foi possível obter resposta de nenhum modelo Gemini.")
        finally:
            self.deletar_arquivo_remoto(file_name)

    def refinar_prompt_cena(
        self,
        cena: Dict[str, Any],
        correcao: str,
        direcao_arte: Dict[str, Any],
        formato: str = "16:9",
    ) -> Dict[str, str]:
        """
        Usa o Gemini para corrigir/refinar o prompt de uma cena específica com base
        no feedback do usuário, preservando a consistência visual do clipe.
        """
        prompt = f"""Você é um Diretor de Fotografia especialista em Black Forest Labs FLUX.2-pro e vídeo generativo.
O usuário revisou a imagem gerada para uma cena do videoclipe e pediu a seguinte correção:

PEDIDO DE CORREÇÃO DO USUÁRIO:
"{correcao}"

DIREÇÃO DE ARTE E CONSISTÊNCIA DO CLIPE:
- Estilo visual: {direcao_arte.get('estilo_visual', '')}
- Paleta de cores: {', '.join(direcao_arte.get('paleta_cores', []))}
- Guia de consistência (EN): {direcao_arte.get('guia_consistencia_personagens', '')}
- Formato: {formato}

CENA ATUAL:
- Seção: {cena.get('secao_musica', '')} ({cena.get('tempo_inicio', '')} - {cena.get('tempo_fim', '')})
- Trecho da letra: {cena.get('trecho_letra', '')}
- Descrição atual (PT): {cena.get('descricao_cena', '')}
- Prompt de imagem atual (EN): {cena.get('prompt_imagem_flux', '')}
- Prompt de vídeo atual (EN): {cena.get('prompt_video_ia', '')}

TAREFA:
Reescreva `prompt_imagem_flux` (em INGLÊS cinematográfico natural para FLUX.2-pro) aplicando rigorosamente a correção pedida pelo usuário, eliminando qualquer elemento estranho ou indesejado, sem textos ou marcas d'água, mantendo coerência visual com o restante do clipe. Atualize também `descricao_cena` (em português) e `prompt_video_ia` (em inglês) para ficarem alinhados.

Retorne EXCLUSIVAMENTE um JSON válido com as chaves:
{{
  "descricao_cena": "string em português",
  "prompt_imagem_flux": "string em inglês otimizada para FLUX.2-pro",
  "prompt_video_ia": "string em inglês otimizada para vídeo IA"
}}"""

        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.6,
                "responseMimeType": "application/json",
            },
        }

        modelos_tentativa = [self.model] + [m for m in GEMINI_MODELOS_FALLBACK if m != self.model]
        ultimo_erro = None
        for modelo in modelos_tentativa:
            url = f"{GEMINI_API_BASE}/v1beta/models/{modelo}:generateContent"
            resp = self.session.post(url, json=payload, timeout=120)
            if resp.status_code == 404:
                ultimo_erro = f"Modelo {modelo} indisponível (404)"
                continue
            if not resp.ok:
                ultimo_erro = f"Erro Gemini ({resp.status_code} - {modelo}): {resp.text}"
                if resp.status_code in (429, 500, 503):
                    continue
                raise RuntimeError(ultimo_erro)

            corpo = resp.json()
            partes = (corpo.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
            texto = "".join(
                p.get("text", "") for p in partes if "text" in p and not p.get("thought")
            ).strip()
            if texto:
                return self._extrair_json(texto)

        raise RuntimeError(ultimo_erro or "Falha ao refinar prompt da cena no Gemini.")

    def subdividir_cena(
        self,
        cena: Dict[str, Any],
        direcao_arte: Dict[str, Any],
        personagens: List[Dict[str, Any]],
        tempo_meio: str,
        formato: str = "16:9",
    ) -> Dict[str, Any]:
        """
        Gera uma nova cena complementar (2ª metade do trecho) com outro ângulo
        de câmera/ação para deixar o videoclipe mais dinâmico e com mais cortes.
        """
        elenco_txt = ", ".join(
            f"{p.get('nome')} (id={p.get('id')})" for p in (personagens or [])
        ) or "Nenhum definido"

        prompt = f"""Você é um Diretor de Videoclipes e Diretor de Fotografia especialista em Black Forest Labs FLUX.2-pro e vídeo generativo.
Estamos aumentando o dinamismo do videoclipe dividindo uma cena longa em 2 planos complementares em sequência.

CENA ORIGINAL (1ª METADE: {cena.get('tempo_inicio', '00:00')} até {tempo_meio}):
- Seção musical: {cena.get('secao_musica', '')}
- Trecho da letra: {cena.get('trecho_letra', '')}
- Emoção / ritmo: {cena.get('emocao_ritmo', '')}
- Personagens na cena original: {cena.get('personagens_na_cena', [])}
- Descrição atual: {cena.get('descricao_cena', '')}
- Enquadramento atual: {cena.get('enquadramento_camera', '')}
- Prompt FLUX atual: {cena.get('prompt_imagem_flux', '')}

DIREÇÃO DE ARTE & ELENCO DO CLIPE:
- Estilo visual: {direcao_arte.get('estilo_visual', '')}
- Paleta de cores: {', '.join(direcao_arte.get('paleta_cores', []))}
- Guia de consistência (EN): {direcao_arte.get('guia_consistencia_personagens', '')}
- Elenco disponível: {elenco_txt}
- Formato: {formato}

TAREFA:
Crie a NOVA CENA COMPLEMENTAR que acontecerá imediatamente depois, de `{tempo_meio}` até `{cena.get('tempo_fim', '00:00')}`.
- Use um enquadramento de câmera DIFERENTE e complementar (ex.: se a cena original era plano aberto, faça close-up emotivo, plano detalhe das mãos/olhar, contra-plano ou reação; se era close-up, abra para plano médio ou detalhe do ambiente).
- Mantenha total continuidade de iluminação, figurino, cenário e personagens.
- `prompt_imagem_flux` e `prompt_video_ia` devem estar em INGLÊS cinematográfico natural (sem textos/marcas d'água).

Retorne EXCLUSIVAMENTE um JSON válido com estas chaves:
{{
  "secao_musica": "{cena.get('secao_musica', '')}",
  "tempo_inicio": "{tempo_meio}",
  "tempo_fim": "{cena.get('tempo_fim', '')}",
  "trecho_letra": "string (continuação da letra ou o mesmo trecho)",
  "emocao_ritmo": "string",
  "personagens_na_cena": {json.dumps(cena.get('personagens_na_cena', []), ensure_ascii=False)},
  "descricao_cena": "string em português descrevendo este novo plano complementar",
  "enquadramento_camera": "string em português (ângulo diferente da cena original)",
  "iluminacao_cores": "string em português",
  "transicao": "string em português",
  "prompt_imagem_flux": "string in English optimized for FLUX.2-pro",
  "prompt_video_ia": "string in English optimized for AI video generation"
}}"""

        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 4096,
                "responseMimeType": "application/json",
            },
        }

        modelos_tentativa = [self.model] + [m for m in GEMINI_MODELOS_FALLBACK if m != self.model]
        ultimo_erro = None
        for modelo in modelos_tentativa:
            url = f"{GEMINI_API_BASE}/v1beta/models/{modelo}:generateContent"
            resp = self.session.post(url, json=payload, timeout=120)
            if resp.status_code == 404:
                ultimo_erro = f"Modelo {modelo} indisponível (404)"
                continue
            if not resp.ok:
                ultimo_erro = f"Erro Gemini ({resp.status_code} - {modelo}): {resp.text}"
                if resp.status_code in (429, 500, 503):
                    continue
                raise RuntimeError(ultimo_erro)

            corpo = resp.json()
            partes = (corpo.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
            texto = "".join(
                p.get("text", "") for p in partes if "text" in p and not p.get("thought")
            ).strip()
            if texto:
                return self._extrair_json(texto)

        raise RuntimeError(ultimo_erro or "Falha ao subdividir cena no Gemini.")


# =============================================================================
# CLIENTE MICROSOFT FOUNDRY — BLACK FOREST LABS FLUX.2-PRO
# =============================================================================


class MicrosoftFoundryFluxClient:
    """
    Cliente REST para geração de imagens no Microsoft Foundry usando o modelo
    Black Forest Labs FLUX.2-pro.

    Endpoint padrão Microsoft Foundry:
        https://<recurso>.services.ai.azure.com/providers/blackforestlabs/v1/flux-2-pro?api-version=preview
    """

    FLUX_PATH = "/providers/blackforestlabs/v1/flux-2-pro"

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        model: str = "FLUX.2-pro",
        api_version: str = "preview",
        output_format: str = "png",
        safety_tolerance: int = 2,
    ):
        if not endpoint or "seu-recurso" in endpoint or "your-resource" in endpoint:
            raise ValueError(
                "AZURE_FOUNDRY_ENDPOINT não configurado. Defina o endpoint do Microsoft Foundry no arquivo .env."
            )
        if not api_key or api_key in ("sua_chave_foundry_aqui", "your-azure-ai-key-here"):
            raise ValueError(
                "AZURE_FOUNDRY_API_KEY não configurada. Defina a chave da API do Microsoft Foundry no arquivo .env."
            )

        self.url = self._normalizar_url(endpoint, api_version)
        self.api_key = api_key
        self.model = model
        self.output_format = "jpeg" if output_format in ("jpg", "jpeg") else "png"
        self.safety_tolerance = safety_tolerance
        self.session = requests.Session()

    @classmethod
    def _normalizar_url(cls, endpoint: str, api_version: str) -> str:
        """
        Aceita tanto o endpoint base do recurso Microsoft Foundry
        (ex.: https://meu-recurso.services.ai.azure.com) quanto a Target URI
        completa copiada do portal Foundry.
        """
        endpoint = endpoint.strip()
        parsed = urlparse(endpoint)
        path = parsed.path.rstrip("/")

        if "/providers/blackforestlabs/" not in path.lower():
            path = f"{path}{cls.FLUX_PATH}"

        query_dict = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if "api-version" not in query_dict and api_version:
            query_dict["api-version"] = api_version

        nova_query = urlencode(query_dict)
        return urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, nova_query, parsed.fragment))

    def gerar_imagem(
        self,
        prompt: str,
        width: int = 1344,
        height: int = 768,
        seed: Optional[int] = None,
        input_image_b64: Optional[str] = None,
        input_images_b64: Optional[List[str]] = None,
    ) -> Tuple[bytes, str]:
        """
        Envia o prompt para o FLUX.2-pro no Microsoft Foundry e retorna
        (bytes_da_imagem, extensao).

        Suporta multi-referência nativa do FLUX.2-pro (até 8 imagens):
        `input_image`, `input_image_2`, ..., `input_image_8`.
        """
        # Garante múltiplos de 16 conforme exigido pelos modelos FLUX
        width = max(256, (width // 16) * 16)
        height = max(256, (height // 16) * 16)

        payload: Dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "width": width,
            "height": height,
            "output_format": self.output_format,
            "safety_tolerance": self.safety_tolerance,
        }
        if seed is not None:
            payload["seed"] = seed

        # Combina lista de referências (input_images_b64) e/ou única referência (input_image_b64)
        refs: List[str] = []
        if input_images_b64:
            refs.extend([r for r in input_images_b64 if r])
        if input_image_b64:
            refs.append(input_image_b64)

        for idx, b64_str in enumerate(refs[:8]):
            chave = "input_image" if idx == 0 else f"input_image_{idx + 1}"
            if "," in b64_str and b64_str.startswith("data:"):
                b64_str = b64_str.split(",", 1)[1]
            payload[chave] = b64_str

        headers_bearer = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        resp = self.session.post(self.url, headers=headers_bearer, json=payload, timeout=180)

        # Fallback automático para cabeçalho api-key caso a instância exija chave cognitiva direta
        if resp.status_code in (401, 403):
            headers_apikey = {
                "Content-Type": "application/json",
                "api-key": self.api_key,
            }
            resp_alt = self.session.post(self.url, headers=headers_apikey, json=payload, timeout=180)
            if resp_alt.ok:
                resp = resp_alt

        if not resp.ok:
            raise RuntimeError(
                f"Erro Microsoft Foundry FLUX.2-pro ({resp.status_code}): {resp.text}"
            )

        # Se o endpoint retornar imagem binária diretamente
        content_type = resp.headers.get("Content-Type", "").lower()
        if content_type.startswith("image/"):
            ext = "jpg" if "jpeg" in content_type else "png"
            return resp.content, ext

        dados = resp.json()
        return self._extrair_bytes_imagem(dados)

    def _extrair_bytes_imagem(self, dados: Dict[str, Any]) -> Tuple[bytes, str]:
        """Extrai bytes da imagem de resposta OpenAI/Foundry (b64_json ou URL)."""
        ext = "jpg" if self.output_format == "jpeg" else "png"

        # Formato padrão Microsoft Foundry: {"data": [{"b64_json": "..."}]}
        lista_data = dados.get("data")
        if isinstance(lista_data, list) and lista_data:
            item = lista_data[0]
            if isinstance(item, dict):
                if item.get("b64_json"):
                    raw = item["b64_json"]
                    if "," in raw and raw.startswith("data:"):
                        raw = raw.split(",", 1)[1]
                    return base64.b64decode(raw), ext
                if item.get("url"):
                    img_resp = self.session.get(item["url"], timeout=120)
                    img_resp.raise_for_status()
                    return img_resp.content, ext

        # Formatos alternativos possíveis (ex.: {"image": "..."} ou {"result": {"sample": "url"}})
        if isinstance(dados.get("b64_json"), str):
            return base64.b64decode(dados["b64_json"]), ext
        if isinstance(dados.get("image"), str):
            return base64.b64decode(dados["image"]), ext
        sample_url = (dados.get("result") or {}).get("sample") if isinstance(dados.get("result"), dict) else None
        if sample_url:
            img_resp = self.session.get(sample_url, timeout=120)
            img_resp.raise_for_status()
            return img_resp.content, ext

        raise RuntimeError(f"Formato de resposta inesperado do FLUX.2-pro: {json.dumps(dados)[:500]}")


# =============================================================================
# EXPORTADORES DO PACOTE DO CLIPE (JSON, MARKDOWN, TXT, HTML STORYBOARD)
# =============================================================================


def salvar_roteiro_markdown(roteiro: Dict[str, Any], pasta_projeto: Path) -> Path:
    analise = roteiro.get("analise_musical", {})
    arte = roteiro.get("direcao_arte", {})
    cenas = roteiro.get("cenas", [])
    meta = roteiro.get("_metadados", {})

    linhas: List[str] = [
        f"# 🎬 Roteiro de Videoclipe — {analise.get('titulo_sugerido', 'Sem Título')}",
        "",
        f"> **Arquivo de áudio:** `{meta.get('arquivo_audio', 'N/A')}`  ",
        f"> **Gerado em:** {meta.get('gerado_em', '')}  ",
        f"> **Análise & Roteiro:** `{meta.get('modelo_gemini', 'Gemini')}` | **Imagens:** `{meta.get('modelo_imagem', 'Microsoft Foundry FLUX.2-pro')}` | **Formato:** `{meta.get('formato', '16:9')}`",
        "",
        "---",
        "",
        "## 🎵 1. Análise Musical & Contexto",
        "",
        f"- **Gênero / Estilo:** {analise.get('genero_estilo', 'N/A')}",
        f"- **BPM Estimado:** {analise.get('bpm_estimado', 'N/A')}",
        f"- **Duração Estimada:** {analise.get('duracao_estimada', 'N/A')}",
        f"- **Idioma:** {analise.get('idioma', 'N/A')}",
        f"- **Clima Emocional:** {analise.get('clima_emocional', 'N/A')}",
        f"- **Instrumentos em Destaque:** {', '.join(analise.get('instrumentos_destaque', []))}",
        "",
        "### 📖 Resumo Narrativo",
        analise.get("resumo_narrativo", ""),
        "",
        "### 📝 Letra Transcrita / Identificada",
        "```text",
        analise.get("transcricao_letra", "").strip(),
        "```",
        "",
        "---",
        "",
        "## 🎨 2. Direção de Arte & Bíblia Visual",
        "",
        f"- **Conceito do Clipe:** {arte.get('conceito_clipe', '')}",
        f"- **Estilo Visual:** {arte.get('estilo_visual', '')}",
        f"- **Ambiente Principal:** {arte.get('ambiente_principal', '')}",
        f"- **Paleta de Cores:** {', '.join(arte.get('paleta_cores', []))}",
        "",
        "### 👤 Guia de Consistência Visual (EN)",
        f"> {arte.get('guia_consistencia_personagens', '')}",
        "",
        "---",
        "",
        "## 🎞️ 3. Timeline Resumida das Cenas",
        "",
        "| # | Tempo | Seção | Câmera / Enquadramento | Transição |",
        "| :-: | :-: | :--- | :--- | :--- |",
    ]

    for c in cenas:
        num = c.get("numero", "")
        tempo = f"{c.get('tempo_inicio', '00:00')} – {c.get('tempo_fim', '00:00')}"
        secao = str(c.get("secao_musica", "")).replace("|", "/")
        cam = str(c.get("enquadramento_camera", "")).replace("|", "/")
        trans = str(c.get("transicao", "")).replace("|", "/")
        linhas.append(f"| {num:02d} | {tempo} | {secao} | {cam} | {trans} |")

    linhas.extend(["", "---", "", "## 🎥 4. Roteiro Cena a Cena & Prompts de Criação", ""])

    for c in cenas:
        num = int(c.get("numero", 0))
        linhas.append(
            f"### Cena {num:02d} — {c.get('secao_musica', '')} (`{c.get('tempo_inicio', '00:00')} – {c.get('tempo_fim', '00:00')}`)"
        )
        linhas.append("")

        img_rel = c.get("imagem_gerada")
        if img_rel:
            linhas.append(f"![Cena {num:02d} - {c.get('secao_musica', '')}]({img_rel})")
            linhas.append("")

        linhas.extend([
            f"- **Trecho da Letra:** *\"{c.get('trecho_letra', '')}\"*",
            f"- **Emoção / Ritmo:** {c.get('emocao_ritmo', '')}",
            f"- **Roteiro da Cena:** {c.get('descricao_cena', '')}",
            f"- **Câmera / Enquadramento:** {c.get('enquadramento_camera', '')}",
            f"- **Iluminação / Cores:** {c.get('iluminacao_cores', '')}",
            f"- **Transição:** {c.get('transicao', '')}",
            "",
            "**🖼️ Prompt de Imagem (FLUX.2-pro):**",
            "```text",
            c.get("prompt_imagem_flux", "").strip(),
            "```",
            "",
            "**🎬 Prompt de Vídeo IA (Veo / Sora / Runway / Kling):**",
            "```text",
            c.get("prompt_video_ia", "").strip(),
            "```",
            "",
            "---",
            "",
        ])

    caminho_md = pasta_projeto / "roteiro_clipe.md"
    caminho_md.write_text("\n".join(linhas), encoding="utf-8")
    return caminho_md


def salvar_prompts_txt(roteiro: Dict[str, Any], pasta_projeto: Path) -> Tuple[Path, Path]:
    cenas = roteiro.get("cenas", [])
    titulo = roteiro.get("analise_musical", {}).get("titulo_sugerido", "Clipe Musical")

    linhas_img = [f"PROMPTS DE IMAGEM (FLUX.2-PRO) — {titulo}", "=" * 70, ""]
    linhas_vid = [f"PROMPTS DE VÍDEO IA (VEO / SORA / RUNWAY / KLING) — {titulo}", "=" * 70, ""]

    for c in cenas:
        num = int(c.get("numero", 0))
        cabecalho = f"[CENA {num:02d} | {c.get('tempo_inicio', '00:00')}-{c.get('tempo_fim', '00:00')} | {c.get('secao_musica', '')}]"
        linhas_img.extend([cabecalho, c.get("prompt_imagem_flux", "").strip(), ""])
        linhas_vid.extend([cabecalho, c.get("prompt_video_ia", "").strip(), ""])

    arq_img = pasta_projeto / "prompts_imagem_flux.txt"
    arq_vid = pasta_projeto / "prompts_video_ia.txt"
    arq_img.write_text("\n".join(linhas_img), encoding="utf-8")
    arq_vid.write_text("\n".join(linhas_vid), encoding="utf-8")
    return arq_img, arq_vid


def salvar_storyboard_html(
    roteiro: Dict[str, Any],
    pasta_projeto: Path,
    caminho_audio: Optional[Path] = None,
) -> Path:
    """Gera um visualizador HTML interativo local (dark mode) com player e botões de cópia."""
    analise = roteiro.get("analise_musical", {})
    arte = roteiro.get("direcao_arte", {})
    cenas = roteiro.get("cenas", [])
    meta = roteiro.get("_metadados", {})

    def esc(val: Any) -> str:
        return html.escape(str(val or ""))

    audio_src = ""
    if caminho_audio and caminho_audio.exists():
        try:
            audio_src = os.path.relpath(caminho_audio.resolve(), pasta_projeto.resolve()).replace("\\", "/")
        except ValueError:
            audio_src = caminho_audio.resolve().as_uri()

    paleta_badges = "".join(
        f'<span class="badge">{esc(cor)}</span>' for cor in arte.get("paleta_cores", [])
    )

    cards_html = []
    for c in cenas:
        num = int(c.get("numero", 0))
        img_rel = c.get("imagem_gerada")
        if img_rel:
            bloco_img = f'<div class="scene-img-wrap"><img src="{esc(img_rel)}" alt="Cena {num:02d}" loading="lazy"/></div>'
        else:
            bloco_img = '<div class="scene-img-placeholder">Imagem ainda não gerada (execute com Microsoft Foundry FLUX.2-pro)</div>'

        prompt_img = c.get("prompt_imagem_flux", "")
        prompt_vid = c.get("prompt_video_ia", "")

        cards_html.append(f"""
        <article class="scene-card">
          <div class="scene-header">
            <span class="scene-num">CENA {num:02d}</span>
            <span class="scene-section">{esc(c.get('secao_musica'))}</span>
            <span class="scene-time">{esc(c.get('tempo_inicio'))} – {esc(c.get('tempo_fim'))}</span>
          </div>
          {bloco_img}
          <div class="scene-body">
            <p class="lyric">“{esc(c.get('trecho_letra'))}”</p>
            <p class="desc">{esc(c.get('descricao_cena'))}</p>
            <div class="meta-grid">
              <div><strong>Câmera:</strong> {esc(c.get('enquadramento_camera'))}</div>
              <div><strong>Iluminação:</strong> {esc(c.get('iluminacao_cores'))}</div>
              <div><strong>Emoção/Ritmo:</strong> {esc(c.get('emocao_ritmo'))}</div>
              <div><strong>Transição:</strong> {esc(c.get('transicao'))}</div>
            </div>
            <div class="prompt-box">
              <div class="prompt-title">
                <span>🖼️ Prompt Imagem (FLUX.2-pro)</span>
                <button onclick="copiarTexto(this)">Copiar</button>
              </div>
              <pre>{esc(prompt_img)}</pre>
            </div>
            <div class="prompt-box">
              <div class="prompt-title">
                <span>🎬 Prompt Vídeo IA (Veo / Sora / Runway / Kling)</span>
                <button onclick="copiarTexto(this)">Copiar</button>
              </div>
              <pre>{esc(prompt_vid)}</pre>
            </div>
          </div>
        </article>
        """)

    player_html = (
        f'<audio controls src="{esc(audio_src)}" style="width:100%;margin-top:14px;"></audio>'
        if audio_src
        else ""
    )

    pagina = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Storyboard — {esc(analise.get('titulo_sugerido', 'Clipe Musical'))}</title>
  <style>
    :root {{
      --bg: #0b0e17;
      --card: #131927;
      --border: #24304a;
      --text: #e6edf7;
      --muted: #93a4c3;
      --accent: #8b5cf6;
      --accent2: #06b6d4;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
      background: radial-gradient(circle at top, #171f35 0%, var(--bg) 55%);
      color: var(--text);
      line-height: 1.55;
      padding: 28px 20px 64px;
    }}
    .container {{ max-width: 1220px; margin: 0 auto; }}
    header {{
      background: linear-gradient(135deg, rgba(139,92,246,.18), rgba(6,182,212,.14));
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 24px 28px;
      margin-bottom: 24px;
    }}
    h1 {{ margin: 0 0 8px; font-size: 1.9rem; }}
    .sub {{ color: var(--muted); font-size: .95rem; margin: 0; }}
    .summary-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 18px;
      margin-bottom: 28px;
    }}
    .panel {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 18px 20px;
    }}
    .panel h2 {{ margin: 0 0 12px; font-size: 1.1rem; color: #c4b5fd; }}
    .badge {{
      display: inline-block;
      background: rgba(139,92,246,.18);
      border: 1px solid rgba(139,92,246,.45);
      color: #ddd6fe;
      padding: 3px 10px;
      border-radius: 999px;
      font-size: .82rem;
      margin: 3px 6px 3px 0;
    }}
    .scenes {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(480px, 1fr));
      gap: 22px;
    }}
    .scene-card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }}
    .scene-header {{
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 12px 16px;
      background: rgba(255,255,255,.03);
      border-bottom: 1px solid var(--border);
    }}
    .scene-num {{
      background: var(--accent);
      color: #fff;
      font-weight: 700;
      font-size: .78rem;
      padding: 3px 9px;
      border-radius: 6px;
    }}
    .scene-section {{ font-weight: 600; }}
    .scene-time {{ margin-left: auto; font-family: monospace; color: var(--accent2); font-size: .9rem; }}
    .scene-img-wrap img {{
      width: 100%;
      display: block;
      aspect-ratio: 16/9;
      object-fit: cover;
      background: #080b12;
    }}
    .scene-img-placeholder {{
      padding: 40px 20px;
      text-align: center;
      color: var(--muted);
      background: #0d1220;
      border-bottom: 1px solid var(--border);
      font-size: .9rem;
    }}
    .scene-body {{ padding: 16px 18px 20px; }}
    .lyric {{
      font-style: italic;
      color: #67e8f9;
      margin: 0 0 10px;
      font-size: .96rem;
    }}
    .desc {{ margin: 0 0 14px; color: var(--text); font-size: .94rem; }}
    .meta-grid {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px 14px;
      font-size: .84rem;
      color: var(--muted);
      margin-bottom: 14px;
      padding: 10px 12px;
      background: rgba(255,255,255,.025);
      border-radius: 10px;
    }}
    .meta-grid strong {{ color: var(--text); }}
    .prompt-box {{
      background: #0a0e18;
      border: 1px solid #1e2942;
      border-radius: 10px;
      margin-top: 10px;
      overflow: hidden;
    }}
    .prompt-title {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 7px 12px;
      font-size: .82rem;
      font-weight: 600;
      background: rgba(139,92,246,.12);
      border-bottom: 1px solid #1e2942;
    }}
    .prompt-title button {{
      background: var(--accent);
      color: #fff;
      border: none;
      border-radius: 6px;
      padding: 4px 10px;
      font-size: .78rem;
      cursor: pointer;
    }}
    .prompt-title button:hover {{ opacity: .88; }}
    .prompt-box pre {{
      margin: 0;
      padding: 10px 12px;
      white-space: pre-wrap;
      word-break: break-word;
      font-family: Consolas, Monaco, monospace;
      font-size: .8rem;
      color: #cbd5e1;
    }}
    @media (max-width: 600px) {{
      .scenes {{ grid-template-columns: 1fr; }}
      .meta-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>🎬 {esc(analise.get('titulo_sugerido', 'Clipe Musical IA'))}</h1>
      <p class="sub">
        {esc(analise.get('genero_estilo'))} • {esc(analise.get('bpm_estimado'))} • {esc(analise.get('duracao_estimada'))}
        • Formato {esc(meta.get('formato', '16:9'))} • Gemini + Microsoft Foundry FLUX.2-pro
      </p>
      {player_html}
    </header>

    <section class="summary-grid">
      <div class="panel">
        <h2>🎵 Análise & Narrativa</h2>
        <p><strong>Clima Emocional:</strong> {esc(analise.get('clima_emocional'))}</p>
        <p>{esc(analise.get('resumo_narrativo'))}</p>
      </div>
      <div class="panel">
        <h2>🎨 Direção de Arte & Consistência</h2>
        <p><strong>Conceito:</strong> {esc(arte.get('conceito_clipe'))}</p>
        <p><strong>Estilo:</strong> {esc(arte.get('estilo_visual'))}</p>
        <div>{paleta_badges}</div>
      </div>
    </section>

    <section class="scenes">
      {''.join(cards_html)}
    </section>
  </div>

  <script>
    function copiarTexto(btn) {{
      const pre = btn.closest('.prompt-box').querySelector('pre');
      navigator.clipboard.writeText(pre.textContent).then(() => {{
        const orig = btn.textContent;
        btn.textContent = 'Copiado!';
        setTimeout(() => btn.textContent = orig, 1500);
      }});
    }}
  </script>
</body>
</html>
"""
    caminho_html = pasta_projeto / "storyboard.html"
    caminho_html.write_text(pagina, encoding="utf-8")
    return caminho_html


def salvar_todos_artefatos(
    roteiro: Dict[str, Any],
    pasta_projeto: Path,
    caminho_audio: Optional[Path] = None,
) -> Dict[str, Path]:
    pasta_projeto.mkdir(parents=True, exist_ok=True)
    arq_json = pasta_projeto / "roteiro_clipe.json"
    arq_json.write_text(json.dumps(roteiro, ensure_ascii=False, indent=2), encoding="utf-8")
    arq_md = salvar_roteiro_markdown(roteiro, pasta_projeto)
    arq_img_txt, arq_vid_txt = salvar_prompts_txt(roteiro, pasta_projeto)
    arq_html = salvar_storyboard_html(roteiro, pasta_projeto, caminho_audio=caminho_audio)
    return {
        "json": arq_json,
        "markdown": arq_md,
        "prompts_imagem": arq_img_txt,
        "prompts_video": arq_vid_txt,
        "html": arq_html,
    }


# =============================================================================
# GERAÇÃO DE IMAGENS DAS CENAS (MICROSOFT FOUNDRY FLUX.2-PRO)
# =============================================================================


# =============================================================================
# MULTI-REFERÊNCIA POR PERSONAGEM (FLUX.2-PRO)
# =============================================================================


def montar_referencias_flux_para_cena(
    roteiro: Dict[str, Any],
    cena: Dict[str, Any],
    pasta_projeto: Path,
    extra_style_ref_b64: Optional[str] = None,
) -> Tuple[str, List[str], List[Dict[str, str]]]:
    """
    Resolve as imagens de referência dos personagens presentes na `cena` para os
    slots nativos do Microsoft Foundry FLUX.2-pro (`input_image`, `input_image_2`, ...).

    Retorna:
        (prompt_enriquecido, lista_base64_refs, metadados_refs_usadas)
    """
    prompt_base = (cena.get("prompt_imagem_flux") or "").strip()
    personagens = roteiro.get("personagens") or []
    ids_cena = cena.get("personagens_na_cena") or []

    # Mapeia por id e por nome (case-insensitive) para máxima robustez
    mapa_por_id = {}
    mapa_por_nome = {}
    for p in personagens:
        pid = str(p.get("id", "")).strip()
        nome = str(p.get("nome", "")).strip()
        if pid:
            mapa_por_id[pid.lower()] = p
        if nome:
            mapa_por_nome[nome.lower()] = p

    selecionados: List[Dict[str, Any]] = []
    vistos = set()
    for ref_id in ids_cena:
        chave = str(ref_id).strip().lower()
        p = mapa_por_id.get(chave) or mapa_por_nome.get(chave)
        if p and p.get("id", p.get("nome")) not in vistos:
            vistos.add(p.get("id", p.get("nome")))
            selecionados.append(p)

    refs_b64: List[str] = []
    refs_info: List[Dict[str, str]] = []
    instrucoes_id: List[str] = []

    for p in selecionados:
        img_rel = p.get("imagem_referencia")
        if not img_rel:
            continue
        arq = pasta_projeto / img_rel
        if not arq.is_file():
            continue
        if len(refs_b64) >= 8:
            break

        slot = "input_image" if len(refs_b64) == 0 else f"input_image_{len(refs_b64) + 1}"
        b64_val = base64.b64encode(arq.read_bytes()).decode("utf-8")
        refs_b64.append(b64_val)

        nome = p.get("nome") or p.get("id") or f"Character {len(refs_b64)}"
        desc = (p.get("descricao_visual") or "").strip()
        refs_info.append({"id": str(p.get("id", "")), "nome": nome, "slot": slot})
        if desc:
            instrucoes_id.append(f"{nome} (exact facial identity and likeness from {slot}; {desc})")
        else:
            instrucoes_id.append(f"{nome} (exact facial identity, hair, and likeness from {slot})")

    # Opcionalmente adiciona referência de estilo da 1ª cena se ainda houver espaço (< 8 slots)
    if extra_style_ref_b64 and len(refs_b64) < 8:
        slot_estilo = "input_image" if len(refs_b64) == 0 else f"input_image_{len(refs_b64) + 1}"
        refs_b64.append(extra_style_ref_b64)
        refs_info.append({"id": "_estilo_cena_1", "nome": "Estilo visual (1ª cena)", "slot": slot_estilo})
        instrucoes_id.append(f"overall lighting and color grading consistent with {slot_estilo}")

    if instrucoes_id:
        prefixo = (
            "Character & visual reference instructions: Maintain strict visual identity for "
            + "; ".join(instrucoes_id)
            + ". Do not copy the reference background; place the character(s) naturally into the scene below. Scene: "
        )
        prompt_final = prefixo + prompt_base
    else:
        prompt_final = prompt_base

    return prompt_final, refs_b64, refs_info


def gerar_imagens_do_roteiro(
    roteiro: Dict[str, Any],
    pasta_projeto: Path,
    flux_client: MicrosoftFoundryFluxClient,
    formato: str = "16:9",
    usar_referencia_consistencia: bool = False,
    caminho_audio: Optional[Path] = None,
) -> int:
    dim = FORMATOS_VIDEO.get(formato, FORMATOS_VIDEO["16:9"])
    width, height = dim["width"], dim["height"]

    pasta_imagens = pasta_projeto / "imagens"
    pasta_imagens.mkdir(parents=True, exist_ok=True)

    cenas = roteiro.get("cenas", [])
    total = len(cenas)
    geradas = 0
    referencia_estilo_b64: Optional[str] = None

    imprimir_info(
        f"Conectando ao Microsoft Foundry ({flux_client.model}) — {width}x{height}px para {total} cenas..."
    )

    for cena in cenas:
        num = int(cena.get("numero", geradas + 1))
        secao = slugify(cena.get("secao_musica", f"cena_{num}"), max_len=24)
        if not (cena.get("prompt_imagem_flux") or "").strip():
            imprimir_aviso(f"Cena {num:02d} sem prompt de imagem. Pulando.")
            continue

        prompt_envio, refs_b64, refs_info = montar_referencias_flux_para_cena(
            roteiro=roteiro,
            cena=cena,
            pasta_projeto=pasta_projeto,
            extra_style_ref_b64=referencia_estilo_b64 if usar_referencia_consistencia else None,
        )
        info_refs = f" [refs: {', '.join(r['nome'] for r in refs_info)}]" if refs_info else ""
        imprimir_info(f"[Cena {num:02d}/{total:02d}] Gerando keyframe ({cena.get('secao_musica', '')}){info_refs}...")
        try:
            img_bytes, ext = flux_client.gerar_imagem(
                prompt=prompt_envio,
                width=width,
                height=height,
                input_images_b64=refs_b64 or None,
            )
            nome_arq = f"cena_{num:02d}_{secao}.{ext}"
            destino = pasta_imagens / nome_arq
            destino.write_bytes(img_bytes)

            cena["imagem_gerada"] = f"imagens/{nome_arq}"
            cena["referencias_usadas"] = refs_info
            geradas += 1
            imprimir_sucesso(f"Cena {num:02d} salva em: {destino}")

            if usar_referencia_consistencia and referencia_estilo_b64 is None:
                referencia_estilo_b64 = base64.b64encode(img_bytes).decode("utf-8")

            salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=caminho_audio)
        except Exception as e:
            imprimir_erro(f"Falha ao gerar imagem da Cena {num:02d}: {e}")
            cena["erro_imagem"] = str(e)
            salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=caminho_audio)

    return geradas


# =============================================================================
# MONTAGEM DO VÍDEO FINAL DO CLIPE (FFMPEG / IMAGEIO-FFMPEG)
# =============================================================================


def segundos_para_tempo(segundos: float) -> str:
    """Converte segundos para string 'MM:SS'."""
    total = max(0, int(round(segundos)))
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


def tempo_para_segundos(tempo_str: str) -> float:
    """Converte 'MM:SS' ou 'HH:MM:SS' para segundos."""
    if not tempo_str:
        return 0.0
    partes = [p.strip() for p in str(tempo_str).split(":") if p.strip()]
    try:
        nums = [float(p.replace(",", ".")) for p in partes]
    except ValueError:
        return 0.0
    if len(nums) == 2:
        return nums[0] * 60.0 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
    if len(nums) == 1:
        return nums[0]
    return 0.0


def encontrar_ffmpeg() -> Optional[str]:
    """Localiza o binário do FFmpeg no PATH do sistema ou via pacote imageio-ffmpeg."""
    bin_path = shutil.which("ffmpeg")
    if bin_path:
        return bin_path
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def montar_video_ffmpeg(
    roteiro: Dict[str, Any],
    pasta_projeto: Path,
    caminho_audio: Path,
    formato: str = "16:9",
    efeito_ken_burns: bool = True,
    fps: int = 24,
) -> Path:
    """
    Monta o videoclipe final em MP4 (H.264 + AAC) juntando todas as imagens das
    cenas sincronizadas aos timestamps do roteiro com a faixa musical original.
    """
    ffmpeg_exe = encontrar_ffmpeg()
    if not ffmpeg_exe:
        raise RuntimeError(
            "FFmpeg não encontrado no sistema. Use o renderizador embutido no navegador "
            "ou instale ffmpeg / 'pip install imageio-ffmpeg'."
        )

    if not caminho_audio.is_file():
        raise FileNotFoundError(f"Arquivo de áudio não encontrado: {caminho_audio}")

    dim = FORMATOS_VIDEO.get(formato, FORMATOS_VIDEO["16:9"])
    # Garante dimensões pares compatíveis com H.264 yuv420p (1280x720 / 720x1280 / 1024x1024)
    if formato == "9:16":
        w, h = 720, 1280
    elif formato == "1:1":
        w, h = 1024, 1024
    else:
        w, h = 1280, 720

    cenas_com_img = []
    for c in roteiro.get("cenas", []):
        img_rel = c.get("imagem_gerada")
        if img_rel:
            img_path = pasta_projeto / img_rel
            if img_path.is_file():
                cenas_com_img.append((c, img_path))

    if not cenas_com_img:
        raise ValueError("Nenhuma cena possui imagem gerada ainda. Gere as imagens antes de montar o clipe.")

    # Calcula duração de cada cena pelos timestamps
    duracoes: List[float] = []
    for idx, (c, _) in enumerate(cenas_com_img):
        t_ini = tempo_para_segundos(c.get("tempo_inicio", ""))
        t_fim = tempo_para_segundos(c.get("tempo_fim", ""))
        dur = t_fim - t_ini
        if dur <= 1.0:
            # Estima pela próxima cena ou usa 10s padrão
            if idx + 1 < len(cenas_com_img):
                prox_ini = tempo_para_segundos(cenas_com_img[idx + 1][0].get("tempo_inicio", ""))
                dur = max(4.0, prox_ini - t_ini) if prox_ini > t_ini else 10.0
            else:
                dur = 12.0
        duracoes.append(max(1.5, min(dur, 60.0)))

    destino_mp4 = pasta_projeto / "clipe_final.mp4"
    tmp_dir = Path(tempfile.mkdtemp(prefix="clipe_ffmpeg_"))

    try:
        segmentos: List[Path] = []
        for idx, ((_, img_path), dur) in enumerate(zip(cenas_com_img, duracoes), start=1):
            seg_path = tmp_dir / f"seg_{idx:03d}.mp4"
            total_frames = max(1, int(round(dur * fps)))

            if efeito_ken_burns:
                # Alterna leve zoom-in e zoom-out suave por cena
                if idx % 2 == 1:
                    zp = f"zoompan=z='min(zoom+0.0007,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s={w}x{h}:fps={fps}"
                else:
                    zp = f"zoompan=z='if(lte(zoom,1.0),1.12,max(1.0,zoom-0.0007))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s={w}x{h}:fps={fps}"
                vf = f"scale={w*2}:{h*2}:force_original_aspect_ratio=increase,crop={w*2}:{h*2},{zp},format=yuv420p"
            else:
                vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps},format=yuv420p"

            cmd_seg = [
                ffmpeg_exe, "-y",
                "-loop", "1",
                "-i", str(img_path),
                "-t", f"{dur:.2f}",
                "-vf", vf,
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-pix_fmt", "yuv420p",
                "-an",
                str(seg_path),
            ]
            res = subprocess.run(cmd_seg, capture_output=True, text=True, timeout=180)
            if res.returncode != 0:
                raise RuntimeError(f"FFmpeg falhou na cena {idx}: {res.stderr[-400:]}")
            segmentos.append(seg_path)

        concat_txt = tmp_dir / "concat.txt"
        concat_linhas = [f"file '{seg.resolve().as_posix()}'" for seg in segmentos]
        concat_txt.write_text("\n".join(concat_linhas), encoding="utf-8")

        # Junta os segmentos de vídeo + faixa musical completa
        cmd_final = [
            ffmpeg_exe, "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-i", str(caminho_audio),
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            str(destino_mp4),
        ]
        res_final = subprocess.run(cmd_final, capture_output=True, text=True, timeout=240)
        if res_final.returncode != 0:
            raise RuntimeError(f"FFmpeg falhou ao unir áudio e vídeo: {res_final.stderr[-400:]}")

        return destino_mp4
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# =============================================================================
# EXIBIÇÃO DE RESUMO NO TERMINAL
# =============================================================================


def exibir_resumo_roteiro(roteiro: Dict[str, Any]) -> None:
    analise = roteiro.get("analise_musical", {})
    arte = roteiro.get("direcao_arte", {})
    cenas = roteiro.get("cenas", [])

    if RICH_DISPONIVEL:
        resumo_texto = (
            f"[bold]Título:[/bold] {analise.get('titulo_sugerido', 'N/A')}\n"
            f"[bold]Estilo:[/bold] {analise.get('genero_estilo', 'N/A')} | "
            f"[bold]BPM:[/bold] {analise.get('bpm_estimado', 'N/A')} | "
            f"[bold]Duração:[/bold] {analise.get('duracao_estimada', 'N/A')}\n"
            f"[bold]Clima:[/bold] {analise.get('clima_emocional', 'N/A')}\n"
            f"[bold]Conceito do Clipe:[/bold] {arte.get('conceito_clipe', 'N/A')}\n"
            f"[bold]Estética:[/bold] {arte.get('estilo_visual', 'N/A')}"
        )
        console.print(Panel(resumo_texto, title="🎬 Análise Musical & Direção de Arte", border_style="cyan"))

        tabela = Table(title=f"🎞️ Roteiro Gerado ({len(cenas)} cenas)", show_lines=True)
        tabela.add_column("#", justify="center", style="bold magenta", width=4)
        tabela.add_column("Tempo", justify="center", style="cyan", width=13)
        tabela.add_column("Seção", style="bold white", width=14)
        tabela.add_column("Descrição da Cena", style="white")
        tabela.add_column("Câmera", style="green", width=24)

        for c in cenas:
            tabela.add_row(
                f"{int(c.get('numero', 0)):02d}",
                f"{c.get('tempo_inicio', '00:00')}-{c.get('tempo_fim', '00:00')}",
                str(c.get("secao_musica", "")),
                str(c.get("descricao_cena", "")),
                str(c.get("enquadramento_camera", "")),
            )
        console.print(tabela)
    else:
        print("\n--- ANÁLISE MUSICAL & DIREÇÃO DE ARTE ---")
        print(f"Título:   {analise.get('titulo_sugerido', 'N/A')}")
        print(f"Estilo:   {analise.get('genero_estilo', 'N/A')} ({analise.get('bpm_estimado', 'N/A')})")
        print(f"Conceito: {arte.get('conceito_clipe', 'N/A')}")
        print(f"\n--- ROTEIRO ({len(cenas)} CENAS) ---")
        for c in cenas:
            print(
                f"Cena {int(c.get('numero', 0)):02d} [{c.get('tempo_inicio')}-{c.get('tempo_fim')}] "
                f"({c.get('secao_musica')}): {c.get('descricao_cena')}"
            )


# =============================================================================
# FLUXO INTERATIVO
# =============================================================================


def fluxo_interativo(dir_inicial: Path) -> Dict[str, Any]:
    imprimir_titulo(
        "🎬 DIRETOR DE CLIPE MUSICAL COM IA",
        "Google Gemini (Áudio -> Roteiro & Prompts) + Microsoft Foundry (FLUX.2-pro)",
    )

    DIR_MUSICAS_PADRAO.mkdir(exist_ok=True)
    DIR_SAIDA_CLIPES.mkdir(parents=True, exist_ok=True)

    print("\n[1] Onde está a música para criar o clipe?")
    print(f"    [1] Pasta dedicada '{dir_inicial}' e músicas geradas em '{DIR_OUTPUTS_AUDIO}' (padrão)")
    print("    [2] Informar outro diretório manualmente")
    print("    [3] Gerar imagens no FLUX.2-pro a partir de um roteiro JSON já existente")

    escolha_origem = input("\nEscolha (1-3) [padrão: 1]: ").strip() or "1"

    if escolha_origem == "3":
        caminho_json = input("Digite o caminho do arquivo roteiro_clipe.json: ").strip().strip('"')
        formato = _perguntar_formato()
        usar_ref = _perguntar_referencia()
        return {
            "modo": "de_roteiro",
            "roteiro_json": Path(caminho_json),
            "formato": formato,
            "usar_referencia": usar_ref,
        }

    diretorios_busca = [dir_inicial, DIR_OUTPUTS_AUDIO]
    if escolha_origem == "2":
        pasta_custom = input("Digite o caminho da pasta onde está a música: ").strip().strip('"')
        if pasta_custom:
            diretorios_busca = [Path(pasta_custom)]

    musicas = listar_musicas_em_diretorios(diretorios_busca)
    caminho_escolhido: Optional[Path] = None

    if musicas:
        print("\n[2] Músicas encontradas:")
        if RICH_DISPONIVEL:
            tabela = Table(show_header=True, header_style="bold cyan")
            tabela.add_column("#", justify="center", width=4)
            tabela.add_column("Arquivo", style="bold white")
            tabela.add_column("Pasta", style="dim")
            tabela.add_column("Tamanho", justify="right", style="green")
            for idx, arq in enumerate(musicas, start=1):
                tabela.add_row(str(idx), arq.name, str(arq.parent), formatar_tamanho(arq.stat().st_size))
            console.print(tabela)
        else:
            for idx, arq in enumerate(musicas, start=1):
                print(f"    [{idx}] {arq.name} ({arq.parent} - {formatar_tamanho(arq.stat().st_size)})")

        selecao = input("\nDigite o NÚMERO da música ou o nome/caminho do arquivo [padrão: 1]: ").strip() or "1"
        if selecao.isdigit() and 1 <= int(selecao) <= len(musicas):
            caminho_escolhido = musicas[int(selecao) - 1]
        else:
            caminho_escolhido = resolver_caminho_musica(selecao.strip('"'), diretorios_busca[0])
    else:
        imprimir_aviso(
            f"Nenhuma música (.mp3, .wav, .m4a, .ogg, .flac) encontrada em: "
            f"{', '.join(str(d) for d in diretorios_busca)}"
        )
        caminho_digitado = input(
            f"Coloque sua música em '{DIR_MUSICAS_PADRAO}/' ou digite o caminho completo do arquivo: "
        ).strip().strip('"')
        if not caminho_digitado:
            sys.exit(0)
        caminho_escolhido = resolver_caminho_musica(caminho_digitado, diretorios_busca[0])

    imprimir_sucesso(f"Música selecionada: {caminho_escolhido}")

    print("\n[3] Estilo Visual do Clipe:")
    for k, desc in ESTILOS_VISUAIS.items():
        print(f"    [{k}] {desc}")
    print("    [8] Personalizado (digitar estética própria)")

    op_estilo = input("\nEscolha o estilo (1-8) [padrão: 1]: ").strip() or "1"
    if op_estilo in ESTILOS_VISUAIS:
        estilo = ESTILOS_VISUAIS[op_estilo]
    else:
        estilo = input("Descreva o estilo visual desejado: ").strip() or ESTILOS_VISUAIS["1"]

    formato = _perguntar_formato()

    cenas_txt = input("\n[5] Quantidade de cenas [Enter para automático cinematográfico (24-36)]: ").strip()
    num_cenas = int(cenas_txt) if cenas_txt.isdigit() and int(cenas_txt) > 0 else None

    print("\n[6] O que deseja gerar agora?")
    print("    [1] Roteiro + Prompts de Imagem/Vídeo (Gemini) + Gerar Imagens no FLUX.2-pro (Microsoft Foundry)")
    print("    [2] Apenas Roteiro + Prompts de Imagem/Vídeo (via Gemini — sem chamar FLUX.2-pro)")
    op_modo = input("\nEscolha (1 ou 2) [padrão: 1]: ").strip() or "1"
    somente_roteiro = op_modo == "2"

    usar_ref = False if somente_roteiro else _perguntar_referencia()

    return {
        "modo": "completo",
        "caminho_audio": caminho_escolhido,
        "estilo": estilo,
        "formato": formato,
        "num_cenas": num_cenas,
        "somente_roteiro": somente_roteiro,
        "usar_referencia": usar_ref,
    }


def _perguntar_formato() -> str:
    print("\n[4] Formato / Proporção das Imagens e Vídeos:")
    print(f"    [1] 16:9 — {FORMATOS_VIDEO['16:9']['nome']}")
    print(f"    [2] 9:16 — {FORMATOS_VIDEO['9:16']['nome']}")
    print(f"    [3] 1:1  — {FORMATOS_VIDEO['1:1']['nome']}")
    op = input("\nEscolha (1-3) [padrão: 1]: ").strip() or "1"
    return {"1": "16:9", "2": "9:16", "3": "1:1"}.get(op, "16:9")


def _perguntar_referencia() -> bool:
    resp = input(
        "\nUsar a 1ª imagem gerada como referência visual (input_image) para manter consistência nas cenas seguintes? (s/N): "
    ).strip().lower()
    return resp in ("s", "sim", "y", "yes")


# =============================================================================
# EXECUÇÃO PRINCIPAL
# =============================================================================


def criar_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Diretor de Clipe Musical IA — Gemini (áudio -> roteiro/prompts) + Microsoft Foundry FLUX.2-pro (imagens)."
    )
    parser.add_argument(
        "-m", "--musica",
        help="Nome ou caminho do arquivo de música (ex.: Nossa_Historia_Versao_1.mp3).",
    )
    parser.add_argument(
        "-d", "--dir",
        default=str(DIR_MUSICAS_PADRAO),
        help=f"Diretório onde procurar a música (padrão: {DIR_MUSICAS_PADRAO}).",
    )
    parser.add_argument(
        "-e", "--estilo",
        default=ESTILOS_VISUAIS["1"],
        help="Estilo visual desejado para o clipe.",
    )
    parser.add_argument(
        "-f", "--formato",
        choices=list(FORMATOS_VIDEO.keys()),
        default="16:9",
        help="Proporção das imagens geradas pelo FLUX.2-pro (padrão: 16:9).",
    )
    parser.add_argument(
        "-c", "--cenas",
        type=int,
        default=None,
        help="Número exato de cenas no roteiro (padrão: automático entre 24 e 36).",
    )
    parser.add_argument(
        "--somente-roteiro",
        action="store_true",
        help="Gera apenas análise, roteiro e prompts (imagem + vídeo) via Gemini, sem chamar o FLUX.2-pro.",
    )
    parser.add_argument(
        "--de-roteiro",
        help="Caminho para um roteiro_clipe.json já gerado para criar as imagens no Microsoft Foundry FLUX.2-pro.",
    )
    parser.add_argument(
        "--referencia-consistencia",
        action="store_true",
        help="Passa a primeira imagem gerada como input_image nas cenas seguintes do FLUX.2-pro.",
    )
    parser.add_argument(
        "--listar",
        action="store_true",
        help="Lista todas as músicas encontradas nos diretórios padrão e encerra.",
    )
    return parser


def main() -> None:
    parser = criar_argument_parser()
    args = parser.parse_args()

    DIR_MUSICAS_PADRAO.mkdir(exist_ok=True)
    DIR_SAIDA_CLIPES.mkdir(parents=True, exist_ok=True)

    if args.listar:
        musicas = listar_musicas_em_diretorios([Path(args.dir), DIR_MUSICAS_PADRAO, DIR_OUTPUTS_AUDIO])
        if not musicas:
            imprimir_aviso(f"Nenhuma música encontrada em '{args.dir}' ou '{DIR_OUTPUTS_AUDIO}'.")
            return
        for arq in musicas:
            print(f"- {arq} ({formatar_tamanho(arq.stat().st_size)})")
        return

    cfg = carregar_configuracoes()

    # Decide entre CLI direto ou modo interativo
    if args.de_roteiro:
        opcoes = {
            "modo": "de_roteiro",
            "roteiro_json": Path(args.de_roteiro),
            "formato": args.formato,
            "usar_referencia": args.referencia_consistencia,
        }
    elif args.musica:
        caminho_audio = resolver_caminho_musica(args.musica, Path(args.dir))
        opcoes = {
            "modo": "completo",
            "caminho_audio": caminho_audio,
            "estilo": args.estilo,
            "formato": args.formato,
            "num_cenas": args.cenas,
            "somente_roteiro": args.somente_roteiro,
            "usar_referencia": args.referencia_consistencia,
        }
    else:
        opcoes = fluxo_interativo(Path(args.dir))

    # --- MODO 1: GERAR IMAGENS A PARTIR DE ROTEIRO JSON EXISTENTE ---
    if opcoes["modo"] == "de_roteiro":
        arq_json: Path = opcoes["roteiro_json"]
        if not arq_json.is_file():
            imprimir_erro(f"Arquivo de roteiro não encontrado: {arq_json}")
            sys.exit(1)

        roteiro = json.loads(arq_json.read_text(encoding="utf-8"))
        pasta_projeto = arq_json.parent
        audio_orig = Path(roteiro.get("_metadados", {}).get("caminho_audio_original", ""))
        caminho_audio = audio_orig if audio_orig.is_file() else None

        flux_client = MicrosoftFoundryFluxClient(
            endpoint=cfg["foundry_endpoint"],
            api_key=cfg["foundry_api_key"],
            model=cfg["foundry_model"],
            api_version=cfg["foundry_api_version"],
            output_format=cfg["foundry_output_format"],
            safety_tolerance=int(cfg["foundry_safety_tolerance"]),
        )
        geradas = gerar_imagens_do_roteiro(
            roteiro=roteiro,
            pasta_projeto=pasta_projeto,
            flux_client=flux_client,
            formato=opcoes["formato"],
            usar_referencia_consistencia=opcoes["usar_referencia"],
            caminho_audio=caminho_audio,
        )
        artefatos = salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=caminho_audio)
        imprimir_sucesso(f"Concluído! {geradas} imagem(ns) gerada(s) em: {pasta_projeto.resolve()}")
        imprimir_info(f"Abra o storyboard visual: {artefatos['html'].resolve()}")
        return

    # --- MODO 2: ANALISAR MÚSICA NO GEMINI + GERAR ROTEIRO + (OPCIONAL) FLUX.2-PRO ---
    caminho_audio: Path = opcoes["caminho_audio"]
    contexto_aux = buscar_contexto_auxiliar(caminho_audio)
    if contexto_aux:
        imprimir_info("Metadados/letra auxiliar encontrados ao lado do áudio e incluídos como apoio.")

    try:
        director = GeminiClipeDirector(
            api_key=cfg["gemini_api_key"],
            model=cfg["gemini_model"],
        )
    except ValueError as e:
        imprimir_erro(str(e))
        sys.exit(1)

    imprimir_info(
        f"Enviando '{caminho_audio.name}' ({formatar_tamanho(caminho_audio.stat().st_size)}) "
        f"para o Google Gemini ({cfg['gemini_model']}) analisar a música e criar o roteiro..."
    )

    try:
        if RICH_DISPONIVEL:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                transient=True,
            ) as progress:
                progress.add_task("Ouvindo a música e dirigindo as cenas no Gemini...", total=None)
                roteiro, modelo_usado = director.analisar_e_roteirizar(
                    caminho_audio=caminho_audio,
                    estilo_visual=opcoes["estilo"],
                    formato=opcoes["formato"],
                    num_cenas=opcoes["num_cenas"],
                    contexto_auxiliar=contexto_aux,
                )
        else:
            roteiro, modelo_usado = director.analisar_e_roteirizar(
                caminho_audio=caminho_audio,
                estilo_visual=opcoes["estilo"],
                formato=opcoes["formato"],
                num_cenas=opcoes["num_cenas"],
                contexto_auxiliar=contexto_aux,
            )
    except Exception as e:
        imprimir_erro(f"Erro ao gerar roteiro no Gemini: {e}")
        sys.exit(1)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    nome_pasta = f"{slugify(caminho_audio.stem, max_len=36)}_{timestamp}"
    pasta_projeto = DIR_SAIDA_CLIPES / nome_pasta

    roteiro["_metadados"] = {
        "arquivo_audio": caminho_audio.name,
        "caminho_audio_original": str(caminho_audio.resolve()),
        "gerado_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "modelo_gemini": modelo_usado,
        "modelo_imagem": cfg["foundry_model"],
        "formato": opcoes["formato"],
        "estilo_solicitado": opcoes["estilo"],
    }

    artefatos = salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=caminho_audio)
    imprimir_sucesso(f"Roteiro completo e prompts salvos em: {pasta_projeto.resolve()}")
    exibir_resumo_roteiro(roteiro)

    if not opcoes["somente_roteiro"]:
        try:
            flux_client = MicrosoftFoundryFluxClient(
                endpoint=cfg["foundry_endpoint"],
                api_key=cfg["foundry_api_key"],
                model=cfg["foundry_model"],
                api_version=cfg["foundry_api_version"],
                output_format=cfg["foundry_output_format"],
                safety_tolerance=int(cfg["foundry_safety_tolerance"]),
            )
            geradas = gerar_imagens_do_roteiro(
                roteiro=roteiro,
                pasta_projeto=pasta_projeto,
                flux_client=flux_client,
                formato=opcoes["formato"],
                usar_referencia_consistencia=opcoes["usar_referencia"],
                caminho_audio=caminho_audio,
            )
            artefatos = salvar_todos_artefatos(roteiro, pasta_projeto, caminho_audio=caminho_audio)
            imprimir_sucesso(f"{geradas}/{len(roteiro.get('cenas', []))} imagens geradas com FLUX.2-pro!")
        except ValueError as e:
            imprimir_aviso(str(e))
            imprimir_info(
                "O roteiro e todos os prompts já foram salvos! Assim que configurar o Microsoft Foundry no .env, "
                f"execute:\n  python gerador_clipe.py --de-roteiro \"{artefatos['json']}\""
            )
        except Exception as e:
            imprimir_erro(f"Erro ao conectar no Microsoft Foundry FLUX.2-pro: {e}")

    print("\n📂 Arquivos gerados para o seu clipe:")
    print(f"   • Roteiro Markdown:     {artefatos['markdown'].resolve()}")
    print(f"   • Storyboard Visual:    {artefatos['html'].resolve()}")
    print(f"   • Prompts FLUX.2-pro:   {artefatos['prompts_imagem'].resolve()}")
    print(f"   • Prompts Vídeo IA:     {artefatos['prompts_video'].resolve()}")
    print(f"   • Dados Estruturados:   {artefatos['json'].resolve()}")


if __name__ == "__main__":
    main()
