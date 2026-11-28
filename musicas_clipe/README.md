# 🎵 Pasta de Músicas para Criação de Clipe

Coloque aqui os arquivos de áudio (`.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`, `.aac`) que você deseja transformar em roteiro de videoclipe e keyframes com IA.

Opcionalmente, se você tiver a letra em um arquivo `.txt` com o mesmo nome da música (por exemplo, `minha_musica.mp3` e `minha_musica.txt`), o script `gerador_clipe.py` também lê esse texto como contexto complementar durante a análise no Google Gemini.

## Como executar

```bash
python gerador_clipe.py
```

Ou indicando diretamente a música:

```bash
python gerador_clipe.py --musica "minha_musica.mp3"
```
