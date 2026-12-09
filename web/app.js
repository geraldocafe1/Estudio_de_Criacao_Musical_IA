// =========================================================================
// ESTÚDIO DE CRIAÇÃO MUSICAL & VIDEOCLIPES IA — FRONTEND (web/app.js)
// =========================================================================
let bibliotecaCache = { musicas_geradas: [], exemplos: [] };
let clipeStatusCache = { ffmpeg_disponivel: false, musicas: [], projetos: [] };
let envStatusCache = {
  ai_music_api_key: false,
  gemini_api_key: false,
  foundry_endpoint: false,
  foundry_api_key: false,
};
let projetoAtual = null;
let cancelarLoteFlag = false;
let prePersonagens = [];
const cenasEmGeracao = new Set();

// Estado do Preview / Renderizador Canvas
let previewAtivo = false;
let previewAnimId = null;
let renderAtivo = false;
let renderAbortController = null;

const LS_KEYS = 'estudio_ia_chaves_v1';

// =========================================================================
// CHAVES, TOKENS E NAVEGAÇÃO
// =========================================================================
function toggleEye(id) {
  const el = document.getElementById(id);
  if (el) el.type = el.type === 'password' ? 'text' : 'password';
}

function alternarPainelChaves(forcarAbrir) {
  const p = document.getElementById('keysPanel');
  if (!p) return;
  if (typeof forcarAbrir === 'boolean') p.classList.toggle('open', forcarAbrir);
  else p.classList.toggle('open');
}

function trocarWorkspace(ws) {
  const isMusica = ws === 'musica';
  document.getElementById('workspaceMusica').style.display = isMusica ? 'block' : 'none';
  document.getElementById('workspaceClipe').style.display = isMusica ? 'none' : 'block';
  document.getElementById('wsTabMusica').classList.toggle('active', isMusica);
  document.getElementById('wsTabClipe').classList.toggle('active', !isMusica);
  if (!isMusica) atualizarStatusClipe();
}

function lerChavesUI() {
  return {
    ai_music_api_key: document.getElementById('cfgMusicKey').value.trim(),
    fal_api_key: document.getElementById('cfgFalKey').value.trim(),
    gemini_api_key: document.getElementById('cfgGeminiKey').value.trim(),
    gemini_model: document.getElementById('cfgGeminiModel').value,
    foundry_endpoint: document.getElementById('cfgFoundryEndpoint').value.trim(),
    foundry_api_key: document.getElementById('cfgFoundryKey').value.trim(),
    foundry_model: document.getElementById('cfgFoundryModel').value.trim() || 'FLUX.2-pro',
    foundry_api_version: document.getElementById('cfgFoundryVersion').value.trim() || 'preview',
  };
}

function persistirChavesLocal() {
  try {
    localStorage.setItem(LS_KEYS, JSON.stringify(lerChavesUI()));
  } catch (e) {}
  atualizarPillsChaves();
}

function carregarChavesLocal() {
  try {
    const salvo = JSON.parse(localStorage.getItem(LS_KEYS) || '{}');
    if (salvo.ai_music_api_key) document.getElementById('cfgMusicKey').value = salvo.ai_music_api_key;
    if (salvo.fal_api_key) document.getElementById('cfgFalKey').value = salvo.fal_api_key;
    if (salvo.gemini_api_key) document.getElementById('cfgGeminiKey').value = salvo.gemini_api_key;
    if (salvo.gemini_model) {
      const selMod = document.getElementById('cfgGeminiModel');
      if ([...selMod.options].some(o => o.value === salvo.gemini_model)) {
        selMod.value = salvo.gemini_model;
      }
    }
    if (salvo.foundry_endpoint) document.getElementById('cfgFoundryEndpoint').value = salvo.foundry_endpoint;
    if (salvo.foundry_api_key) document.getElementById('cfgFoundryKey').value = salvo.foundry_api_key;
    if (salvo.foundry_model) document.getElementById('cfgFoundryModel').value = salvo.foundry_model;
    if (salvo.foundry_api_version) document.getElementById('cfgFoundryVersion').value = salvo.foundry_api_version;
  } catch (e) {}
}

async function carregarStatusEnv() {
  try {
    const resp = await fetch('/api/config-chaves');
    const data = await resp.json();
    envStatusCache = data.env_status || envStatusCache;
    const defs = data.defaults || {};
    if (!document.getElementById('cfgFoundryEndpoint').value && defs.foundry_endpoint) {
      document.getElementById('cfgFoundryEndpoint').value = defs.foundry_endpoint;
    }
    if (defs.foundry_model && !localStorage.getItem(LS_KEYS)) {
      document.getElementById('cfgFoundryModel').value = defs.foundry_model;
    }
    if (defs.foundry_api_version && !localStorage.getItem(LS_KEYS)) {
      document.getElementById('cfgFoundryVersion').value = defs.foundry_api_version;
    }
    if (defs.gemini_model && !localStorage.getItem(LS_KEYS)) {
      const selMod = document.getElementById('cfgGeminiModel');
      if ([...selMod.options].some(o => o.value === defs.gemini_model)) {
        selMod.value = defs.gemini_model;
      }
    }
    atualizarPillsChaves();
  } catch (e) {
    atualizarPillsChaves();
  }
}

function atualizarPillsChaves() {
  const ui = lerChavesUI();
  const musicOk = Boolean(ui.ai_music_api_key || ui.fal_api_key || envStatusCache.ai_music_api_key);
  const geminiOk = Boolean(ui.gemini_api_key || envStatusCache.gemini_api_key);
  const foundryOk = Boolean(
    (ui.foundry_endpoint || envStatusCache.foundry_endpoint) &&
    (ui.foundry_api_key || envStatusCache.foundry_api_key)
  );

  const pM = document.getElementById('pillMusic');
  pM.className = 'pill ' + (musicOk ? 'ok' : 'warn');
  pM.textContent = musicOk ? '✔ Música API configurada' : '⚠ Música API pendente';

  const pG = document.getElementById('pillGemini');
  pG.className = 'pill ' + (geminiOk ? 'ok' : 'warn');
  pG.textContent = geminiOk ? '✔ Google Gemini configurado' : '⚠ Gemini Key pendente';

  const pF = document.getElementById('pillFoundry');
  pF.className = 'pill ' + (foundryOk ? 'ok' : 'warn');
  pF.textContent = foundryOk ? '✔ Microsoft Foundry FLUX.2-pro pronto' : '⚠ Foundry FLUX.2-pro pendente';
}

async function salvarChavesNoEnv() {
  const box = document.getElementById('keysStatusBox');
  box.style.display = 'block';
  box.className = 'status-box info';
  box.textContent = 'Salvando chaves no arquivo .env...';
  try {
    const resp = await fetch('/api/config-chaves', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(lerChavesUI()),
    });
    const data = await resp.json();
    if (data.sucesso) {
      box.className = 'status-box success';
      box.textContent = '✔ ' + data.mensagem;
      await carregarStatusEnv();
    } else {
      box.className = 'status-box error';
      box.textContent = data.erro || 'Erro ao salvar .env';
    }
  } catch (e) {
    box.className = 'status-box error';
    box.textContent = 'Erro de conexão: ' + e.message;
  }
}

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function abrirLightbox(url) {
  document.getElementById('lightboxImg').src = url;
  document.getElementById('lightbox').classList.add('open');
}

function fecharLightbox() {
  document.getElementById('lightbox').classList.remove('open');
}

function mostrarStatus(elId, tipo, htmlMsg) {
  const box = document.getElementById(elId);
  if (!box) return;
  box.style.display = 'block';
  box.className = 'status-box ' + tipo;
  box.innerHTML = htmlMsg;
}

// =========================================================================
// WORKSPACE 1: ESTÚDIO MUSICAL
// =========================================================================
function atualizarDicaMotor() {
  const motor = document.getElementById('motor').value;
  const hint = document.getElementById('motorHint');
  if (motor === 'google_lyria_pro') {
    hint.innerText = '🌟 Lyria 3 Pro (até 3 min nos planos pagos) em conjunto com o Gemini 4 Neon — usa sua GEMINI_API_KEY (🔑 Chaves & Tokens ou .env) e aceita texto + foto/vídeo.';
  } else if (motor === 'google_lyria_35') {
    hint.innerText = '🌟 Lyria 3.5 (produção completa de estúdio) — usa sua GEMINI_API_KEY e aceita entrada multimodal (texto + foto/vídeo).';
  } else if (motor === 'google_lyria_clip') {
    hint.innerText = '⚡ Lyria 3 Clip (prévia rápida de 30 segundos — ideal para plano gratuito e testes rápidos) — usa sua GEMINI_API_KEY.';
  } else if (motor === 'aimusicapi') {
    hint.innerText = '✅ Suno AI (AIMusicAPI.ai) — usa o token acima, ou a Suno/AIMusicAPI Key em 🔑 Chaves & Tokens, ou o .env.';
  } else {
    hint.innerText = '🔑 Usa o token acima ou o Fal.ai Token salvo em 🔑 Chaves & Tokens.';
  }
}

function limparMidiaMultimodal() {
  const inp = document.getElementById('midiaMultimodalInput');
  if (inp) inp.value = '';
  const box = document.getElementById('compositorStatusBox');
  if (box) box.style.display = 'none';
}

async function lerMidiaMultimodalSelecionada() {
  const inp = document.getElementById('midiaMultimodalInput');
  const file = inp && inp.files && inp.files[0];
  if (!file) return { midia_b64: '', midia_mime: '' };
  const dataUrl = await lerArquivoComoDataURL(file);
  return { midia_b64: dataUrl, midia_mime: file.type || 'image/jpeg' };
}

async function comporLetraComGemini4() {
  const tema = document.getElementById('temaCompositor').value.trim();
  const estilo = document.getElementById('tags').value.trim();
  const negative_tags = (document.getElementById('negativeTags')?.value || '').trim();
  const midia = await lerMidiaMultimodalSelecionada();
  if (!tema && !midia.midia_b64) {
    mostrarStatus('compositorStatusBox', 'warning', 'Descreva a ideia da música acima ou anexe uma foto/vídeo de inspiração.');
    return;
  }

  const ui = lerChavesUI();
  const btn = document.getElementById('btnComporLetra');
  btn.disabled = true;
  btn.textContent = '⏳ Gemini 4 Neon compondo letra e arranjo...';
  mostrarStatus('compositorStatusBox', 'info', '🧠 Gemini 4 Neon criando título, arranjo detalhado (BPM/instrumentos) e letra estruturada para o Lyria 3 Pro...');

  try {
    const resp = await fetch('/api/compor-letra', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tema,
        estilo,
        negative_tags,
        gemini_api_key: ui.gemini_api_key,
        gemini_model: ui.gemini_model || 'gemini-4-neon',
        midia_b64: midia.midia_b64,
        midia_mime: midia.midia_mime,
      }),
    });
    const data = await resp.json();
    if (!data.sucesso) {
      mostrarStatus('compositorStatusBox', 'error', escapeHtml(data.erro || 'Erro ao compor letra.'));
      return;
    }
    if (data.titulo) document.getElementById('titulo').value = data.titulo;
    if (data.tags) document.getElementById('tags').value = data.tags;
    if (data.letra) document.getElementById('letra').value = data.letra;
    mostrarStatus(
      'compositorStatusBox',
      'success',
      `✔ Composto com <strong>${escapeHtml(data.modelo_usado || 'gemini-4-neon')}</strong>! ${escapeHtml(data.arranjo_notas || 'Título, tags e letra preenchidos abaixo — agora basta clicar em ✨ Gerar Música Completa com Lyria 3 Pro.')}`
    );
  } catch (e) {
    mostrarStatus('compositorStatusBox', 'error', 'Erro de conexão: ' + escapeHtml(e.message));
  } finally {
    btn.disabled = false;
    btn.textContent = '🧠 Compor Letra & Arranjo (Gemini 4 Neon)';
  }
}

function obterTokenParaMotor(motor) {
  const direto = document.getElementById('token').value.trim();
  if (direto) return direto;
  const ui = lerChavesUI();
  if (motor.startsWith('google_lyria')) return ui.gemini_api_key;
  if (motor.startsWith('fal_')) return ui.fal_api_key;
  return ui.ai_music_api_key;
}

function mudarAba(aba) {
  document.getElementById('tabGeradas').classList.toggle('active', aba === 'geradas');
  document.getElementById('tabExemplos').classList.toggle('active', aba === 'exemplos');
  document.getElementById('listaGeradas').style.display = aba === 'geradas' ? 'flex' : 'none';
  document.getElementById('listaExemplos').style.display = aba === 'exemplos' ? 'flex' : 'none';
}

async function carregarBiblioteca() {
  try {
    const resp = await fetch('/api/biblioteca');
    bibliotecaCache = await resp.json();
    renderizarBiblioteca();
  } catch (e) {
    console.error('Erro ao carregar biblioteca:', e);
  }
}

function carregarNoEditor(titulo, tags, letra, negativeTags = '') {
  document.getElementById('titulo').value = titulo;
  document.getElementById('tags').value = tags;
  const negEl = document.getElementById('negativeTags');
  if (negEl) negEl.value = negativeTags || '';
  if (letra) document.getElementById('letra').value = letra;
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function renderizarBiblioteca() {
  const elGeradas = document.getElementById('listaGeradas');
  const elExemplos = document.getElementById('listaExemplos');

  if (!bibliotecaCache.musicas_geradas || bibliotecaCache.musicas_geradas.length === 0) {
    elGeradas.innerHTML = '<p class="hint">Nenhuma música salva em outputs/ ainda.</p>';
  } else {
    elGeradas.innerHTML = '';
    bibliotecaCache.musicas_geradas.forEach((m, idx) => {
      const div = document.createElement('div');
      div.className = 'music-item';
      const durStr = m.duracao ? ` • ${Math.round(Number(m.duracao))}s` : '';
      div.innerHTML = `
        <div class="music-header">
          ${m.capa ? `<img src="${escapeHtml(m.capa)}" class="music-cover" alt="Capa">` : '<div class="music-cover" style="display:flex;align-items:center;justify-content:center;">🎵</div>'}
          <div class="music-meta">
            <h4>${escapeHtml(m.titulo)}</h4>
            <span class="music-badge">${escapeHtml(m.motor)}${durStr}</span>
          </div>
        </div>
        <audio controls style="width: 100%; height: 34px;">
          <source src="${escapeHtml(m.arquivo)}" type="audio/mpeg">
        </audio>
        <div class="prompt-preview"><strong>Prompt:</strong> ${escapeHtml(m.tags)}</div>
        <div class="item-actions">
          <button type="button" class="btn btn-secondary btn-sm" id="btnLoadGerada${idx}">📋 Carregar</button>
          <button type="button" class="btn btn-cyan btn-sm" id="btnClipeGerada${idx}">🎬 Gerar Clipe</button>
        </div>
      `;
      elGeradas.appendChild(div);
      document.getElementById(`btnLoadGerada${idx}`).onclick = () => carregarNoEditor(m.titulo, m.tags, m.letra, m.negative_tags || '');
      document.getElementById(`btnClipeGerada${idx}`).onclick = () => abrirMusicaNoEstudioClipe(m.arquivo, m.titulo);
    });
  }

  elExemplos.innerHTML = '';
  (bibliotecaCache.exemplos || []).forEach((ex, idx) => {
    const div = document.createElement('div');
    div.className = 'music-item';
    div.innerHTML = `
      <div class="music-meta">
        <h4>${escapeHtml(ex.titulo)}</h4>
        <span class="music-badge">${escapeHtml(ex.id)}</span>
      </div>
      <div class="prompt-preview"><strong>Prompt:</strong> ${escapeHtml(ex.tags)}</div>
      <button type="button" class="btn btn-secondary btn-sm" id="btnLoadEx${idx}">✨ Usar este Exemplo no Editor</button>
    `;
    elExemplos.appendChild(div);
    document.getElementById(`btnLoadEx${idx}`).onclick = () => carregarNoEditor(ex.titulo, ex.tags, ex.letra, ex.negative_tags || '');
  });
}

function inicializarPresets() {
  document.querySelectorAll('.preset-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.preset-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      document.getElementById('tags').value = btn.dataset.tags;
      const negEl = document.getElementById('negativeTags');
      if (negEl) negEl.value = btn.dataset.exclude || '';
    });
  });
}

function inserirTag(tag) {
  const textarea = document.getElementById('letra');
  const start = textarea.selectionStart;
  const end = textarea.selectionEnd;
  textarea.value = textarea.value.substring(0, start) + tag + textarea.value.substring(end);
  textarea.focus();
  textarea.selectionStart = textarea.selectionEnd = start + tag.length;
}

async function dispararGeracao() {
  const titulo = document.getElementById('titulo').value.trim();
  const tags = document.getElementById('tags').value.trim();
  const negative_tags = (document.getElementById('negativeTags')?.value || '').trim();
  const letra = document.getElementById('letra').value.trim();
  const motor = document.getElementById('motor').value;
  const token = obterTokenParaMotor(motor);
  const btn = document.getElementById('btnGerar');

  btn.disabled = true;
  btn.innerText = '⏳ Enviando para a IA...';
  mostrarStatus('statusBox', 'info', 'Conectando ao motor selecionado...');

  try {
    const midia = motor.startsWith('google_lyria') ? await lerMidiaMultimodalSelecionada() : { midia_b64: '', midia_mime: '' };
    const resp = await fetch('/api/gerar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        titulo,
        tags,
        negative_tags,
        letra,
        motor,
        token,
        midia_b64: midia.midia_b64,
        midia_mime: midia.midia_mime,
      }),
    });
    const data = await resp.json();

    if (data.modo === 'rascunho') {
      mostrarStatus('statusBox', 'warning', `<strong>⚠️ Modo Rascunho:</strong> ${escapeHtml(data.mensagem)}<br>Arquivo: <code>outputs/${escapeHtml(data.arquivo_salvo)}</code>`);
    } else if (data.sucesso && data.audio_url_direto) {
      mostrarStatus('statusBox', 'success', `
        <h3 style="margin-bottom:0.5rem;">🎵 "${escapeHtml(titulo)}" gerada com ${escapeHtml(data.motor)}!</h3>
        <audio controls autoplay style="width: 100%; margin: 0.5rem 0 0.8rem;">
          <source src="${escapeHtml(data.audio_url_direto)}" type="audio/mpeg">
        </audio>
        <div style="display:flex; flex-wrap:wrap; gap:0.6rem;">
          <a href="${escapeHtml(data.audio_url_direto)}" download="${escapeHtml(data.arquivo_nome || 'musica.mp3')}" class="btn btn-success btn-sm">⬇️ Baixar MP3</a>
          <button type="button" class="btn btn-cyan btn-sm" onclick="abrirMusicaNoEstudioClipe('${escapeHtml(data.audio_url_direto)}', '${escapeHtml(titulo)}')">🎬 Gerar Clipe desta Música</button>
        </div>
      `);
      carregarBiblioteca();
    } else if (data.sucesso) {
      const res = data.resultado || {};
      const taskId = res.request_id || res.taskId || res.task_id || res.id || (res.data && (res.data.taskId || res.data.task_id || res.data.id));
      const statusUrl = res.status_url || '';
      const responseUrl = res.response_url || '';
      mostrarStatus('statusBox', 'info',
        `<strong>🎉 Enviado para geração!</strong><br>Motor: <code>${escapeHtml(motor)}</code> | ID: <code>${escapeHtml(taskId || JSON.stringify(res))}</code><br><br>` +
        '<div id="pollingStatus">⏳ Sintetizando música... Aguarde cerca de 1 minuto.</div>'
      );
      if (taskId) iniciarMonitoramento(taskId, motor, token, statusUrl, responseUrl, titulo, tags, letra);
    } else {
      mostrarStatus('statusBox', 'warning', escapeHtml(data.erro || 'Ocorreu um erro ao gerar.'));
    }
  } catch (e) {
    mostrarStatus('statusBox', 'error', 'Erro de conexão: ' + escapeHtml(e.message));
  } finally {
    btn.disabled = false;
    btn.innerText = '✨ Gerar Música Completa';
  }
}

async function iniciarMonitoramento(taskId, motor, token, statusUrl, responseUrl, titulo, tags, letra) {
  const pStatus = document.getElementById('pollingStatus');
  let tentativas = 0;
  const maxTentativas = 36;

  const intervalo = setInterval(async () => {
    tentativas++;
    if (pStatus) pStatus.innerText = `⏳ Sintetizando áudio... Verificação ${tentativas}/${maxTentativas}`;
    try {
      const params = new URLSearchParams({ taskId, motor, token, statusUrl, responseUrl });
      const resp = await fetch(`/api/status-task?${params.toString()}`);
      const data = await resp.json();

      let audioUrl = data.audio_url || null;
      let sunoData = null;
      if (!audioUrl) {
        if (data && data.data && Array.isArray(data.data)) sunoData = data.data;
        else if (data?.data?.response?.sunoData) sunoData = data.data.response.sunoData;
        else if (data?.response?.sunoData) sunoData = data.response.sunoData;
        if (sunoData && sunoData.length > 0) audioUrl = sunoData[0].audio_url || sunoData[0].stream_audio_url;
      }

      if (audioUrl) {
        clearInterval(intervalo);
        let arquivoLocal = audioUrl;
        try {
          const saveResp = await fetch('/api/clipe/garantir-audio-local', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url: audioUrl, titulo, tags, letra, motor }),
          });
          const saveData = await saveResp.json();
          if (saveData.sucesso && saveData.arquivo) arquivoLocal = saveData.arquivo;
        } catch (e) {}

        const nomeArquivo = `${titulo.replace(/\s+/g, '_')}.mp3`;
        const urlDownload = `/api/download?url=${encodeURIComponent(arquivoLocal)}&nome=${encodeURIComponent(nomeArquivo)}`;
        mostrarStatus('statusBox', 'success', `
          <h3 style="margin-bottom:0.5rem;">🎵 "${escapeHtml(titulo)}" está pronta!</h3>
          <audio controls autoplay style="width: 100%; margin: 0.5rem 0 0.8rem;">
            <source src="${escapeHtml(arquivoLocal)}" type="audio/mpeg">
          </audio>
          <div style="display:flex; flex-wrap:wrap; gap:0.6rem;">
            <a href="${urlDownload}" download="${escapeHtml(nomeArquivo)}" class="btn btn-success btn-sm">⬇️ Baixar MP3</a>
            <button type="button" class="btn btn-cyan btn-sm" onclick="abrirMusicaNoEstudioClipe('${escapeHtml(arquivoLocal)}', '${escapeHtml(titulo)}')">🎬 Gerar Clipe desta Música</button>
          </div>
        `);
        carregarBiblioteca();
        return;
      }

      if (tentativas >= maxTentativas) {
        clearInterval(intervalo);
        if (pStatus) pStatus.innerText = 'O processamento está demorando mais que o normal. Verifique no painel da API.';
      }
    } catch (err) {
      console.error('Erro no polling:', err);
    }
  }, 10000);
}

async function abrirMusicaNoEstudioClipe(arquivoUrl, titulo) {
  trocarWorkspace('clipe');
  await atualizarStatusClipe();
  const sel = document.getElementById('clipeMusicaSelect');
  let encontrado = false;
  for (const opt of sel.options) {
    if (opt.value === arquivoUrl) {
      sel.value = arquivoUrl;
      encontrado = true;
      break;
    }
  }
  if (!encontrado && arquivoUrl) {
    const opt = new Option(`${titulo || arquivoUrl} (${arquivoUrl})`, arquivoUrl, true, true);
    sel.add(opt);
  }
  atualizarPlayerMusicaClipe();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

// =========================================================================
// WORKSPACE 2: ESTÚDIO DE CLIPE IA
// =========================================================================
async function atualizarStatusClipe() {
  try {
    const resp = await fetch('/api/clipe/status');
    clipeStatusCache = await resp.json();

    const selM = document.getElementById('clipeMusicaSelect');
    const atualM = selM.value;
    selM.innerHTML = '';
    if (!clipeStatusCache.musicas.length) {
      selM.add(new Option('Nenhuma música encontrada — envie uma ao lado', ''));
    } else {
      clipeStatusCache.musicas.forEach(m => {
        const label = `[${m.origem}] ${m.nome} (${m.tamanho_mb} MB)`;
        selM.add(new Option(label, m.arquivo));
      });
      if (atualM && [...selM.options].some(o => o.value === atualM)) selM.value = atualM;
    }
    atualizarPlayerMusicaClipe();

    const selP = document.getElementById('selectProjetoSalvo');
    const atualP = projetoAtual?.projeto_id || selP.value;
    selP.innerHTML = '<option value="">-- Novo projeto de clipe --</option>';
    clipeStatusCache.projetos.forEach(p => {
      const icone = p.tem_video ? '🎬' : (p.cenas_com_imagem > 0 ? '🖼️' : '📝');
      const label = `${icone} ${p.titulo} (${p.cenas_com_imagem}/${p.total_cenas} cenas • ${p.formato})`;
      selP.add(new Option(label, p.projeto_id));
    });
    if (atualP && [...selP.options].some(o => o.value === atualP)) selP.value = atualP;

    const pillV = document.getElementById('pillMotorVideo');
    const btnFfmpeg = document.getElementById('btnGerarFfmpeg');
    if (clipeStatusCache.ffmpeg_disponivel) {
      pillV.className = 'pill ok';
      pillV.textContent = '⚡ FFmpeg disponível + Renderizador Navegador';
      btnFfmpeg.style.display = 'inline-flex';
    } else {
      pillV.className = 'pill ok';
      pillV.textContent = '🎬 Renderizador HD no Navegador pronto (sem FFmpeg)';
      btnFfmpeg.style.display = 'none';
    }
  } catch (e) {
    console.error('Erro ao atualizar status do clipe:', e);
  }
}

function atualizarPlayerMusicaClipe() {
  const url = document.getElementById('clipeMusicaSelect').value;
  const player = document.getElementById('clipeAudioSelecionado');
  if (url) {
    player.src = url;
    player.style.display = 'block';
  } else {
    player.style.display = 'none';
  }
}

async function enviarMusicaComputador() {
  const input = document.getElementById('uploadMusicaInput');
  const file = input.files[0];
  if (!file) {
    mostrarStatus('clipeRoteiroStatus', 'warning', 'Selecione um arquivo de áudio (.mp3, .wav, .m4a...) primeiro.');
    return;
  }
  mostrarStatus('clipeRoteiroStatus', 'info', `Enviando "${escapeHtml(file.name)}" para musicas_clipe/...`);
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const resp = await fetch('/api/clipe/upload-musica', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename: file.name, data_b64: reader.result }),
      });
      const data = await resp.json();
      if (data.sucesso) {
        mostrarStatus('clipeRoteiroStatus', 'success', `✔ Música "${escapeHtml(data.nome)}" enviada e selecionada!`);
        await atualizarStatusClipe();
        document.getElementById('clipeMusicaSelect').value = data.arquivo;
        atualizarPlayerMusicaClipe();
        input.value = '';
      } else {
        mostrarStatus('clipeRoteiroStatus', 'error', escapeHtml(data.erro));
      }
    } catch (e) {
      mostrarStatus('clipeRoteiroStatus', 'error', 'Erro no upload: ' + escapeHtml(e.message));
    }
  };
  reader.readAsDataURL(file);
}

async function aoSelecionarProjetoSalvo() {
  const pid = document.getElementById('selectProjetoSalvo').value;
  if (!pid) {
    projetoAtual = null;
    document.getElementById('projetoAtivoArea').style.display = 'none';
    return;
  }
  try {
    const resp = await fetch(`/api/clipe/projeto?id=${encodeURIComponent(pid)}`);
    const data = await resp.json();
    if (data.sucesso) {
      carregarProjetoNaUI(data);
    } else {
      mostrarStatus('clipeRoteiroStatus', 'error', escapeHtml(data.erro));
    }
  } catch (e) {
    mostrarStatus('clipeRoteiroStatus', 'error', 'Erro ao abrir projeto: ' + escapeHtml(e.message));
  }
}

function lerArquivoComoDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('Falha ao ler arquivo de imagem.'));
    reader.readAsDataURL(file);
  });
}

async function adicionarPrePersonagem() {
  const nome = document.getElementById('prePersNome').value.trim();
  const papel = document.getElementById('prePersPapel').value.trim();
  const inputFoto = document.getElementById('prePersFoto');
  if (!nome) {
    mostrarStatus('clipeRoteiroStatus', 'warning', 'Informe o nome do personagem para adicionar.');
    return;
  }
  let imagem_b64 = '';
  let filename = '';
  if (inputFoto.files[0]) {
    imagem_b64 = await lerArquivoComoDataURL(inputFoto.files[0]);
    filename = inputFoto.files[0].name;
  }
  prePersonagens.push({ nome, papel, descricao_visual: papel, imagem_b64, filename });
  document.getElementById('prePersNome').value = '';
  document.getElementById('prePersPapel').value = '';
  inputFoto.value = '';
  renderizarPrePersonagens();
}

function removerPrePersonagem(idx) {
  prePersonagens.splice(idx, 1);
  renderizarPrePersonagens();
}

function renderizarPrePersonagens() {
  const el = document.getElementById('prePersonagensLista');
  if (!prePersonagens.length) {
    el.innerHTML = '';
    return;
  }
  el.innerHTML = prePersonagens.map((p, idx) => `
    <div class="cast-card ${p.imagem_b64 ? 'has-photo' : ''}">
      <div class="cast-top">
        ${p.imagem_b64
          ? `<img src="${p.imagem_b64}" class="cast-avatar" onclick="abrirLightbox('${p.imagem_b64}')">`
          : '<div class="cast-avatar">👤</div>'}
        <div class="cast-info" style="flex:1;">
          <h4>${escapeHtml(p.nome)}</h4>
          <p>${escapeHtml(p.papel || 'Sem descrição')}</p>
          <span class="music-badge" style="margin-top:4px;">${p.imagem_b64 ? '✔ Com foto ref' : 'Sem foto ainda'}</span>
        </div>
        <button type="button" class="btn btn-danger btn-sm" onclick="removerPrePersonagem(${idx})">✕</button>
      </div>
    </div>
  `).join('');
}

function aoMudarQtdCenas() {
  const sel = document.getElementById('clipeNumCenas').value;
  document.getElementById('clipeNumCenasCustom').style.display = sel === 'custom' ? 'block' : 'none';
}

function obterNumCenasSelecionado() {
  const sel = document.getElementById('clipeNumCenas').value;
  if (sel === 'custom') {
    const val = parseInt(document.getElementById('clipeNumCenasCustom').value, 10);
    return (val && val > 0) ? val : null;
  }
  return sel ? parseInt(sel, 10) : null;
}

async function gerarRoteiroClipe() {
  const musica = document.getElementById('clipeMusicaSelect').value;
  if (!musica) {
    mostrarStatus('clipeRoteiroStatus', 'warning', 'Selecione ou envie uma música primeiro.');
    return;
  }
  const ui = lerChavesUI();
  const btn = document.getElementById('btnGerarRoteiro');
  btn.disabled = true;
  btn.textContent = '⏳ Gemini está ouvindo a música e dirigindo as cenas...';
  mostrarStatus('clipeRoteiroStatus', 'info', '🎧 Enviando áudio para a API do Google Gemini. Com mais cenas (24–60), a roteirização pode levar de 25 a 60 segundos...');

  try {
    const resp = await fetch('/api/clipe/gerar-roteiro', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        musica,
        estilo: document.getElementById('clipeEstilo').value,
        formato: document.getElementById('clipeFormato').value,
        num_cenas: obterNumCenasSelecionado(),
        instrucoes_extras: document.getElementById('clipeInstrucoesExtras').value.trim(),
        personagens: prePersonagens,
        gemini_api_key: ui.gemini_api_key,
        gemini_model: ui.gemini_model,
        foundry_model: ui.foundry_model,
      }),
    });
    const data = await resp.json();
    if (!data.sucesso) {
      mostrarStatus('clipeRoteiroStatus', 'error', `<strong>Erro no Gemini:</strong> ${escapeHtml(data.erro)}<br><span class="hint">Verifique sua <code>GEMINI_API_KEY</code> no botão 🔑 Chaves & Tokens.</span>`);
      return;
    }
    mostrarStatus('clipeRoteiroStatus', 'success', `✔ Roteiro com <strong>${data.roteiro.cenas.length} cenas</strong> gerado com sucesso! Agora gere as imagens das cenas abaixo no Microsoft Foundry FLUX.2-pro.`);
    await atualizarStatusClipe();
    carregarProjetoNaUI(data);
    document.getElementById('projetoAtivoArea').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (e) {
    mostrarStatus('clipeRoteiroStatus', 'error', 'Erro de conexão: ' + escapeHtml(e.message));
  } finally {
    btn.disabled = false;
    btn.textContent = '🧠 Ouvir Música & Gerar Roteiro de Cenas com Gemini';
  }
}

function carregarProjetoNaUI(data) {
  projetoAtual = data;
  pararPreviewSincronizado();
  document.getElementById('projetoAtivoArea').style.display = 'flex';

  const selP = document.getElementById('selectProjetoSalvo');
  if ([...selP.options].some(o => o.value === data.projeto_id)) selP.value = data.projeto_id;

  const r = data.roteiro;
  const analise = r.analise_musical || {};
  const arte = r.direcao_arte || {};
  const meta = r._metadados || {};

  document.getElementById('projTituloHeader').textContent = `🎬 ${analise.titulo_sugerido || data.projeto_id} (${meta.formato || '16:9'})`;
  document.getElementById('linkStoryboardHtml').href = data.storyboard_url;
  document.getElementById('linkRoteiroMd').href = data.roteiro_md_url;
  document.getElementById('btnAbrirStoryboardFinal').href = data.storyboard_url;

  const paletaHtml = (arte.paleta_cores || []).map(c => `<span class="color-chip">${escapeHtml(c)}</span>`).join('');
  document.getElementById('projResumoGrid').innerHTML = `
    <div class="info-panel">
      <h4>🎵 Análise Musical</h4>
      <p><strong>Estilo:</strong> ${escapeHtml(analise.genero_estilo)} • <strong>BPM:</strong> ${escapeHtml(analise.bpm_estimado)} • <strong>Duração:</strong> ${escapeHtml(analise.duracao_estimada)}</p>
      <p style="margin-top:0.4rem;"><strong>Clima:</strong> ${escapeHtml(analise.clima_emocional)}</p>
      <p style="margin-top:0.4rem;">${escapeHtml(analise.resumo_narrativo)}</p>
      ${analise.transcricao_letra ? `<details style="margin-top:0.6rem;"><summary style="cursor:pointer;color:#a78bfa;font-weight:600;">📝 Ver letra transcrita</summary><pre style="white-space:pre-wrap;font-size:0.78rem;color:#cbd5e1;margin-top:0.5rem;">${escapeHtml(analise.transcricao_letra)}</pre></details>` : ''}
    </div>
    <div class="info-panel">
      <h4>🎨 Direção de Arte & Consistência</h4>
      <p><strong>Conceito:</strong> ${escapeHtml(arte.conceito_clipe)}</p>
      <p style="margin-top:0.4rem;"><strong>Estética:</strong> ${escapeHtml(arte.estilo_visual)}</p>
      <div style="margin-top:0.45rem;">${paletaHtml}</div>
      ${arte.guia_consistencia_personagens ? `<details style="margin-top:0.6rem;"><summary style="cursor:pointer;color:#a78bfa;font-weight:600;">👤 Guia de Consistência Visual (EN)</summary><p style="font-size:0.8rem;color:#cbd5e1;margin-top:0.4rem;">${escapeHtml(arte.guia_consistencia_personagens)}</p></details>` : ''}
    </div>
  `;

  renderizarElencoProjeto();
  renderizarGradeCenas();

  if (data.video_url) {
    exibirVideoFinal(data.video_url);
  } else {
    document.getElementById('videoFinalArea').style.display = 'none';
  }
}

// =========================================================================
// ELENCO & IMAGENS DE REFERÊNCIA POR PERSONAGEM
// =========================================================================
function renderizarElencoProjeto() {
  if (!projetoAtual) return;
  const elenco = projetoAtual.roteiro.personagens || [];
  const comFoto = elenco.filter(p => Boolean(p.imagem_url)).length;
  document.getElementById('contadorPersonagensFoto').textContent =
    `${comFoto} de ${elenco.length} personagem(ns) com foto de referência`;

  const grid = document.getElementById('projElencoGrid');
  if (!elenco.length) {
    grid.innerHTML = '<p class="hint">Nenhum personagem cadastrado ainda. Adicione um personagem abaixo com foto de referência para manter o mesmo rosto nas cenas.</p>';
    return;
  }

  grid.innerHTML = '';
  elenco.forEach(p => {
    const pid = p.id;
    const temFoto = Boolean(p.imagem_url);
    const card = document.createElement('div');
    card.className = 'cast-card' + (temFoto ? ' has-photo' : '');
    card.innerHTML = `
      <div class="cast-top">
        ${temFoto
          ? `<img src="${escapeHtml(p.imagem_url)}" class="cast-avatar" alt="${escapeHtml(p.nome)}" onclick="abrirLightbox('${escapeHtml(p.imagem_url)}')">`
          : '<div class="cast-avatar" title="Envie uma foto de referência">👤</div>'}
        <div class="cast-info" style="flex:1;">
          <h4>${escapeHtml(p.nome)}</h4>
          <p>${escapeHtml(p.papel || p.descricao_visual || 'Personagem do clipe')}</p>
          <span class="music-badge" style="margin-top:4px; ${temFoto ? 'color:#67e8f9;' : 'color:#fcd34d;'}">
            ${temFoto ? '✔ Foto de referência ativa' : '⚠ Sem foto de referência'}
          </span>
        </div>
      </div>
      <div style="display:flex; flex-wrap:wrap; gap:0.4rem; margin-top:auto;">
        <label class="btn btn-cyan btn-sm" style="cursor:pointer;">
          📤 ${temFoto ? 'Trocar Foto' : 'Enviar Foto'}
          <input type="file" accept="image/*" style="display:none;" onchange="enviarFotoPersonagem('${escapeHtml(pid)}', this)">
        </label>
        ${temFoto ? `<button type="button" class="btn btn-warning btn-sm" onclick="removerFotoPersonagem('${escapeHtml(pid)}')">🗑️ Sem Foto</button>` : ''}
        <button type="button" class="btn btn-danger btn-sm" onclick="excluirPersonagem('${escapeHtml(pid)}')">❌</button>
      </div>
    `;
    grid.appendChild(card);
  });
}

async function adicionarPersonagemNoProjeto() {
  if (!projetoAtual) return;
  const nome = document.getElementById('novoPersNome').value.trim();
  const papel = document.getElementById('novoPersPapel').value.trim();
  const inputFoto = document.getElementById('novoPersFoto');
  if (!nome) {
    mostrarStatus('elencoStatusBox', 'warning', 'Informe o nome do personagem.');
    return;
  }
  let imagem_b64 = '';
  let filename = '';
  if (inputFoto.files[0]) {
    imagem_b64 = await lerArquivoComoDataURL(inputFoto.files[0]);
    filename = inputFoto.files[0].name;
  }
  mostrarStatus('elencoStatusBox', 'info', `Salvando personagem "${escapeHtml(nome)}"...`);
  try {
    const resp = await fetch('/api/clipe/personagem/salvar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projeto_id: projetoAtual.projeto_id,
        nome,
        papel,
        descricao_visual: papel,
        imagem_b64,
        filename,
      }),
    });
    const data = await resp.json();
    if (!data.sucesso) {
      mostrarStatus('elencoStatusBox', 'error', escapeHtml(data.erro));
      return;
    }
    projetoAtual = data;
    document.getElementById('novoPersNome').value = '';
    document.getElementById('novoPersPapel').value = '';
    inputFoto.value = '';
    renderizarElencoProjeto();
    renderizarGradeCenas();
    mostrarStatus('elencoStatusBox', 'success', `✔ Personagem "${escapeHtml(nome)}" adicionado! Clique nos chips de personagem em cada cena abaixo para ativá-lo.`);
  } catch (e) {
    mostrarStatus('elencoStatusBox', 'error', 'Erro: ' + escapeHtml(e.message));
  }
}

async function enviarFotoPersonagem(persId, inputEl) {
  if (!projetoAtual || !inputEl.files[0]) return;
  const file = inputEl.files[0];
  mostrarStatus('elencoStatusBox', 'info', `Enviando foto de referência (${escapeHtml(file.name)})...`);
  try {
    const imagem_b64 = await lerArquivoComoDataURL(file);
    const resp = await fetch('/api/clipe/personagem/salvar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projeto_id: projetoAtual.projeto_id,
        id: persId,
        imagem_b64,
        filename: file.name,
      }),
    });
    const data = await resp.json();
    if (!data.sucesso) {
      mostrarStatus('elencoStatusBox', 'error', escapeHtml(data.erro));
      return;
    }
    projetoAtual = data;
    renderizarElencoProjeto();
    renderizarGradeCenas();
    mostrarStatus('elencoStatusBox', 'success', '✔ Foto de referência vinculada! As cenas com este personagem agora enviarão esta foto ao FLUX.2-pro.');
  } catch (e) {
    mostrarStatus('elencoStatusBox', 'error', 'Erro ao enviar foto: ' + escapeHtml(e.message));
  } finally {
    inputEl.value = '';
  }
}

async function removerFotoPersonagem(persId) {
  if (!projetoAtual) return;
  const resp = await fetch('/api/clipe/personagem/remover-foto', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projeto_id: projetoAtual.projeto_id, id: persId }),
  });
  const data = await resp.json();
  if (data.sucesso) {
    projetoAtual = data;
    renderizarElencoProjeto();
    renderizarGradeCenas();
    mostrarStatus('elencoStatusBox', 'info', 'Foto de referência removida.');
  }
}

async function excluirPersonagem(persId) {
  if (!projetoAtual) return;
  if (!confirm('Remover este personagem do elenco do clipe?')) return;
  const resp = await fetch('/api/clipe/personagem/remover', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projeto_id: projetoAtual.projeto_id, id: persId }),
  });
  const data = await resp.json();
  if (data.sucesso) {
    projetoAtual = data;
    renderizarElencoProjeto();
    renderizarGradeCenas();
    mostrarStatus('elencoStatusBox', 'info', 'Personagem removido do elenco.');
  }
}

async function alternarPersonagemNaCena(cenaNum, persId) {
  if (!projetoAtual) return;
  const cena = (projetoAtual.roteiro.cenas || []).find(c => Number(c.numero) === Number(cenaNum));
  if (!cena) return;
  const atual = new Set((cena.personagens_na_cena || []).map(x => String(x)));
  if (atual.has(persId)) atual.delete(persId);
  else atual.add(persId);

  const resp = await fetch('/api/clipe/atualizar-cena', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      projeto_id: projetoAtual.projeto_id,
      cena_numero: cenaNum,
      personagens_na_cena: [...atual],
    }),
  });
  const data = await resp.json();
  if (data.sucesso) {
    projetoAtual = data;
    renderizarGradeCenas();
  }
}

// =========================================================================
// PASSO 2: GRADE DE CENAS, FLUX.2-PRO, CORREÇÃO E EXPANSÃO
// =========================================================================
function renderizarGradeCenas() {
  if (!projetoAtual) return;
  const cenas = projetoAtual.roteiro.cenas || [];
  const formato = projetoAtual.roteiro._metadados?.formato || '16:9';
  const mediaClass = formato === '9:16' ? 'vertical' : (formato === '1:1' ? 'square' : '');
  const comImagem = cenas.filter(c => Boolean(c.imagem_url)).length;

  document.getElementById('contadorCenasProntas').textContent = `${comImagem} / ${cenas.length} cenas com imagem`;
  const pct = cenas.length ? Math.round((comImagem / cenas.length) * 100) : 0;
  document.getElementById('progressoCenasFill').style.width = `${pct}%`;

  const prontidao = document.getElementById('clipeProntidaoTexto');
  if (cenas.length > 0 && comImagem === cenas.length) {
    prontidao.innerHTML = `<strong style="color:#6ee7b7;">✔ Todas as ${cenas.length} cenas possuem imagens geradas!</strong> Você já pode pré-visualizar ou gerar o vídeo final do clipe abaixo.`;
  } else if (comImagem > 0) {
    prontidao.innerHTML = `<strong style="color:#fcd34d;">⚡ ${comImagem} de ${cenas.length} cenas já têm imagem.</strong> Você pode gerar as restantes acima ou já testar/montar o clipe com as cenas prontas.`;
  } else {
    prontidao.textContent = 'Gere as imagens das cenas no Passo 2 antes de montar o vídeo do clipe.';
  }

  const grid = document.getElementById('scenesGrid');
  grid.innerHTML = '';

  cenas.forEach(c => {
    const num = Number(c.numero);
    const temImg = Boolean(c.imagem_url);
    const card = document.createElement('article');
    card.className = 'scene-card' + (temImg ? ' has-image' : '');
    card.id = `sceneCard_${num}`;

    const revBadge = c.revisao > 1 ? `<span class="music-badge" style="margin-left:4px;">v${c.revisao}</span>` : '';

    const elenco = projetoAtual.roteiro.personagens || [];
    const ativosSet = new Set((c.personagens_na_cena || []).map(x => String(x).toLowerCase()));
    let chipsHtml = '';
    const refsAtivasComFoto = [];
    if (elenco.length > 0) {
      chipsHtml = '<div class="scene-chars-wrap"><span style="font-size:0.74rem;color:#9ca3af;margin-right:2px;">👤 Personagens:</span>';
      elenco.forEach(p => {
        const ativo = ativosSet.has(String(p.id).toLowerCase()) || ativosSet.has(String(p.nome).toLowerCase());
        const temFotoP = Boolean(p.imagem_url);
        if (ativo && temFotoP) {
          const slot = refsAtivasComFoto.length === 0 ? 'input_image' : `input_image_${refsAtivasComFoto.length + 1}`;
          refsAtivasComFoto.push(`${p.nome} (${slot})`);
        }
        const cls = ativo ? (temFotoP ? 'active-photo' : 'active-nophoto') : '';
        const avatarMini = temFotoP ? `<img src="${escapeHtml(p.imagem_url)}" alt="">` : '';
        const statusIcon = ativo ? (temFotoP ? '✔' : '⚠') : '+';
        chipsHtml += `<button type="button" class="char-chip ${cls}" title="Clique para incluir/remover ${escapeHtml(p.nome)} nesta cena" onclick="alternarPersonagemNaCena(${num}, '${escapeHtml(p.id)}')">${avatarMini}${escapeHtml(p.nome)} ${statusIcon}</button>`;
      });
      chipsHtml += '</div>';
    }
    const refsLineHtml = refsAtivasComFoto.length
      ? `<div class="ref-used-line">🔗 Multi-ref FLUX.2-pro: ${escapeHtml(refsAtivasComFoto.join(', '))}</div>`
      : '';

    card.innerHTML = `
      <div class="scene-head">
        <span class="scene-num">CENA ${String(num).padStart(2, '0')}</span>
        <span class="scene-sec">${escapeHtml(c.secao_musica)}${revBadge}</span>
        <span class="scene-time">${escapeHtml(c.tempo_inicio)} – ${escapeHtml(c.tempo_fim)}</span>
      </div>
      <div class="scene-media ${mediaClass}" id="sceneMedia_${num}">
        ${temImg
          ? `<img src="${escapeHtml(c.imagem_url)}" alt="Cena ${num}" onclick="abrirLightbox('${escapeHtml(c.imagem_url)}')">`
          : `<div class="scene-placeholder">
               <div style="font-size:2rem;">🖼️</div>
               <div>Imagem ainda não gerada</div>
               <button type="button" class="btn btn-cyan btn-sm" onclick="gerarImagemCena(${num})">✨ Gerar no FLUX.2-pro</button>
             </div>`}
      </div>
      <div class="scene-body">
        ${chipsHtml}
        ${refsLineHtml}
        <div class="scene-lyric">“${escapeHtml(c.trecho_letra)}”</div>
        <div class="scene-desc">${escapeHtml(c.descricao_cena)}</div>
        <div class="scene-meta-small">
          <strong>Câmera:</strong> ${escapeHtml(c.enquadramento_camera)} • <strong>Luz:</strong> ${escapeHtml(c.iluminacao_cores)}
        </div>

        <div class="scene-actions">
          ${!temImg
            ? `<button type="button" class="btn btn-cyan btn-sm" onclick="gerarImagemCena(${num})">🖼️ Gerar Imagem</button>`
            : `<button type="button" class="btn btn-warning btn-sm" onclick="alternarBoxCorrecao(${num})">🔄 Corrigir & Regerar</button>
               <button type="button" class="btn btn-danger btn-sm" onclick="removerImagemCena(${num})">🗑️ Remover Foto</button>`}
          <button type="button" class="btn btn-secondary btn-sm" onclick="alternarEditorPrompts(${num})">✏️ Prompts</button>
          <button type="button" class="btn btn-secondary btn-sm" title="Subdividir esta cena em 2 planos complementares com Gemini" onclick="dividirCenaEmDois(${num})">✂️ Dividir em 2</button>
          <button type="button" class="btn btn-danger btn-sm" title="Excluir esta cena do roteiro" onclick="removerCenaCompleta(${num})">❌ Excluir Cena</button>
        </div>

        <div class="correction-box" id="corrBox_${num}">
          <label for="corrTxt_${num}" style="color:#fde68a;">🛠️ O que ficou estranho ou deseja corrigir nesta cena?</label>
          <textarea class="compact" id="corrTxt_${num}" placeholder="Ex.: remover pessoa extra no fundo, trocar roupa para jaqueta preta, rosto mais natural sem distorção, tirar texto da placa..."></textarea>
          <label class="checkbox-label">
            <input type="checkbox" id="corrGemini_${num}" checked>
            ✨ Usar Gemini para reescrever o prompt com a correção (mantendo consistência)
          </label>
          <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
            <button type="button" class="btn btn-primary btn-sm" onclick="regerarComCorrecao(${num})">🚀 Corrigir & Regerar Cena</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="alternarBoxCorrecao(${num})">Cancelar</button>
          </div>
        </div>

        <div class="prompts-editor" id="promptBox_${num}">
          <label>🖼️ Prompt de Imagem (FLUX.2-pro — EN):</label>
          <textarea class="prompt-area" id="editFlux_${num}">${escapeHtml(c.prompt_imagem_flux)}</textarea>
          <label>🎬 Prompt de Vídeo IA (Veo / Sora / Runway — EN):</label>
          <textarea class="prompt-area" id="editVideo_${num}">${escapeHtml(c.prompt_video_ia)}</textarea>
          <div style="display:flex; gap:0.45rem; flex-wrap:wrap;">
            <button type="button" class="btn btn-success btn-sm" onclick="salvarPromptsCena(${num})">💾 Salvar Prompts</button>
            <button type="button" class="btn btn-cyan btn-sm" onclick="salvarERegerarCena(${num})">🎨 Salvar & Gerar Imagem</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="copiarCampo('editVideo_${num}', this)">📋 Copiar Prompt Vídeo</button>
          </div>
        </div>
      </div>
    `;
    grid.appendChild(card);
    if (cenasEmGeracao.has(num)) {
      definirCarregandoCena(num, true, 'Gerando imagem no Microsoft Foundry FLUX.2-pro...');
    }
  });
}

function alternarBoxCorrecao(num) {
  const box = document.getElementById(`corrBox_${num}`);
  if (box) box.classList.toggle('open');
}

function alternarEditorPrompts(num) {
  const box = document.getElementById(`promptBox_${num}`);
  if (box) box.classList.toggle('open');
}

function copiarCampo(elId, btn) {
  const val = document.getElementById(elId)?.value || '';
  navigator.clipboard.writeText(val).then(() => {
    const orig = btn.textContent;
    btn.textContent = '✔ Copiado!';
    setTimeout(() => (btn.textContent = orig), 1500);
  });
}

function definirCarregandoCena(num, carregando, msg) {
  const card = document.getElementById(`sceneCard_${num}`);
  const media = document.getElementById(`sceneMedia_${num}`);
  if (!card || !media) return;
  card.classList.toggle('busy', carregando);
  const antigo = media.querySelector('.scene-overlay-loader');
  if (antigo) antigo.remove();
  if (carregando) {
    const div = document.createElement('div');
    div.className = 'scene-overlay-loader';
    div.innerHTML = `<div class="spinner"></div><div>${escapeHtml(msg || 'Gerando imagem no FLUX.2-pro...')}</div>`;
    media.appendChild(div);
  }
}

async function gerarImagemCena(cenaNum, opts = {}) {
  if (!projetoAtual) return false;
  const ui = lerChavesUI();
  cenasEmGeracao.add(Number(cenaNum));
  definirCarregandoCena(
    cenaNum,
    true,
    opts.correcao ? 'Refinando prompt e regerando no FLUX.2-pro...' : 'Gerando imagem no Microsoft Foundry FLUX.2-pro...'
  );

  try {
    const resp = await fetch('/api/clipe/gerar-imagem-cena', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projeto_id: projetoAtual.projeto_id,
        cena_numero: cenaNum,
        correcao: opts.correcao || '',
        usar_gemini_correcao: Boolean(opts.usarGeminiCorrecao),
        prompt_custom: opts.promptCustom || '',
        usar_referencia_consistencia: document.getElementById('chkRefConsistencia').checked,
        formato: projetoAtual.roteiro._metadados?.formato || '16:9',
        gemini_api_key: ui.gemini_api_key,
        gemini_model: ui.gemini_model,
        foundry_endpoint: ui.foundry_endpoint,
        foundry_api_key: ui.foundry_api_key,
        foundry_model: ui.foundry_model,
        foundry_api_version: ui.foundry_api_version,
      }),
    });
    const data = await resp.json();
    cenasEmGeracao.delete(Number(cenaNum));
    if (!data.sucesso) {
      definirCarregandoCena(cenaNum, false);
      mostrarStatus('clipeCenasStatus', 'error', `<strong>Erro na Cena ${cenaNum}:</strong> ${escapeHtml(data.erro)}<br><span class="hint">Confira Endpoint e API Key do Microsoft Foundry em 🔑 Chaves & Tokens.</span>`);
      return false;
    }
    projetoAtual = data;
    renderizarGradeCenas();
    mostrarStatus('clipeCenasStatus', 'success', `✔ Imagem da <strong>Cena ${String(cenaNum).padStart(2, '0')}</strong> gerada com sucesso no FLUX.2-pro!`);
    return true;
  } catch (e) {
    cenasEmGeracao.delete(Number(cenaNum));
    definirCarregandoCena(cenaNum, false);
    mostrarStatus('clipeCenasStatus', 'error', `Erro de conexão na Cena ${cenaNum}: ${escapeHtml(e.message)}`);
    return false;
  }
}

async function regerarComCorrecao(cenaNum) {
  const correcao = document.getElementById(`corrTxt_${cenaNum}`).value.trim();
  const usarGemini = document.getElementById(`corrGemini_${cenaNum}`).checked;
  if (!correcao) {
    mostrarStatus('clipeCenasStatus', 'warning', `Descreva o que deseja corrigir na Cena ${cenaNum} (ou use o editor de Prompts para regerar).`);
    return;
  }
  await gerarImagemCena(cenaNum, { correcao, usarGeminiCorrecao: usarGemini });
}

async function salvarPromptsCena(cenaNum, silencioso = false) {
  if (!projetoAtual) return;
  const prompt_imagem_flux = document.getElementById(`editFlux_${cenaNum}`).value.trim();
  const prompt_video_ia = document.getElementById(`editVideo_${cenaNum}`).value.trim();
  const resp = await fetch('/api/clipe/atualizar-cena', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      projeto_id: projetoAtual.projeto_id,
      cena_numero: cenaNum,
      prompt_imagem_flux,
      prompt_video_ia,
    }),
  });
  const data = await resp.json();
  if (data.sucesso) {
    projetoAtual = data;
    if (!silencioso) mostrarStatus('clipeCenasStatus', 'success', `✔ Prompts da Cena ${String(cenaNum).padStart(2, '0')} salvos!`);
  } else {
    mostrarStatus('clipeCenasStatus', 'error', escapeHtml(data.erro));
  }
}

async function salvarERegerarCena(cenaNum) {
  const prompt_imagem_flux = document.getElementById(`editFlux_${cenaNum}`).value.trim();
  await salvarPromptsCena(cenaNum, true);
  await gerarImagemCena(cenaNum, { promptCustom: prompt_imagem_flux });
}

async function removerImagemCena(cenaNum) {
  if (!projetoAtual) return;
  const resp = await fetch('/api/clipe/remover-imagem', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projeto_id: projetoAtual.projeto_id, cena_numero: cenaNum }),
  });
  const data = await resp.json();
  if (data.sucesso) {
    projetoAtual = data;
    renderizarGradeCenas();
    mostrarStatus('clipeCenasStatus', 'info', `🗑️ Imagem da Cena ${String(cenaNum).padStart(2, '0')} removida. Você já pode gerar uma nova imagem para ela.`);
  } else {
    mostrarStatus('clipeCenasStatus', 'error', escapeHtml(data.erro));
  }
}

async function removerCenaCompleta(cenaNum) {
  if (!projetoAtual) return;
  if (!confirm(`Deseja excluir a Cena ${String(cenaNum).padStart(2, '0')} do roteiro? As cenas restantes serão renumeradas.`)) return;
  const resp = await fetch('/api/clipe/remover-cena', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projeto_id: projetoAtual.projeto_id, cena_numero: cenaNum }),
  });
  const data = await resp.json();
  if (data.sucesso) {
    projetoAtual = data;
    renderizarGradeCenas();
    mostrarStatus('clipeCenasStatus', 'info', `❌ Cena ${String(cenaNum).padStart(2, '0')} removida do roteiro.`);
  } else {
    mostrarStatus('clipeCenasStatus', 'error', escapeHtml(data.erro));
  }
}

async function dividirCenaEmDois(cenaNum) {
  if (!projetoAtual) return;
  const ui = lerChavesUI();
  definirCarregandoCena(cenaNum, true, 'Dividindo cena em 2 planos no Gemini...');
  mostrarStatus('clipeCenasStatus', 'info', `✂️ Criando novo plano complementar para a Cena ${String(cenaNum).padStart(2, '0')} via Gemini...`);
  try {
    const resp = await fetch('/api/clipe/dividir-cena', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projeto_id: projetoAtual.projeto_id,
        cena_numero: cenaNum,
        gemini_api_key: ui.gemini_api_key,
        gemini_model: ui.gemini_model,
      }),
    });
    const data = await resp.json();
    if (!data.sucesso) {
      definirCarregandoCena(cenaNum, false);
      mostrarStatus('clipeCenasStatus', 'error', escapeHtml(data.erro));
      return;
    }
    projetoAtual = data;
    renderizarGradeCenas();
    mostrarStatus('clipeCenasStatus', 'success', `✔ Cena ${String(cenaNum).padStart(2, '0')} dividida em 2 planos! Agora o roteiro tem <strong>${data.roteiro.cenas.length} cenas</strong>.`);
    atualizarStatusClipe();
  } catch (e) {
    definirCarregandoCena(cenaNum, false);
    mostrarStatus('clipeCenasStatus', 'error', 'Erro ao dividir cena: ' + escapeHtml(e.message));
  }
}

async function expandirCenasProjeto(qtd = 8) {
  if (!projetoAtual) return;
  const ui = lerChavesUI();
  const btn = document.getElementById('btnExpandirCenas');
  btn.disabled = true;
  btn.textContent = `⏳ Criando +${qtd} cenas no Gemini...`;
  mostrarStatus('clipeCenasStatus', 'info', `✨ Subdividindo as ${qtd} cenas mais longas em novos planos cinematográficos via Gemini (preservando todas as imagens já geradas)...`);
  try {
    const resp = await fetch('/api/clipe/expandir-cenas', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projeto_id: projetoAtual.projeto_id,
        qtd_adicional: qtd,
        gemini_api_key: ui.gemini_api_key,
        gemini_model: ui.gemini_model,
      }),
    });
    const data = await resp.json();
    if (!data.sucesso) {
      mostrarStatus('clipeCenasStatus', 'error', escapeHtml(data.erro));
      return;
    }
    projetoAtual = data;
    renderizarGradeCenas();
    mostrarStatus('clipeCenasStatus', 'success', `🎉 <strong>+${data.adicionadas} novas cenas</strong> adicionadas! Agora o clipe tem <strong>${data.roteiro.cenas.length} cenas</strong>. Clique em <strong>Gerar Imagens de Todas as Cenas Pendentes</strong> para preencher as novas fotos.`);
    atualizarStatusClipe();
  } catch (e) {
    mostrarStatus('clipeCenasStatus', 'error', 'Erro ao expandir cenas: ' + escapeHtml(e.message));
  } finally {
    btn.disabled = false;
    btn.textContent = '➕ Adicionar +8 Cenas (Mais Dinâmico)';
  }
}

async function gerarTodasImagensPendentes() {
  if (!projetoAtual) return;
  const pendentes = (projetoAtual.roteiro.cenas || []).filter(c => !c.imagem_url).map(c => Number(c.numero));
  if (!pendentes.length) {
    mostrarStatus('clipeCenasStatus', 'success', '✔ Todas as cenas já possuem imagem gerada!');
    return;
  }

  cancelarLoteFlag = false;
  const btnTodas = document.getElementById('btnGerarTodas');
  const btnParar = document.getElementById('btnPararLote');
  btnTodas.disabled = true;
  btnParar.style.display = 'inline-flex';

  const paralelismo = Math.max(1, Math.min(3, parseInt(document.getElementById('selectParalelismoLote')?.value || '2', 10) || 2));
  const fila = [...pendentes];
  let okCount = 0;
  let falhas = 0;

  const usarRef = document.getElementById('chkRefConsistencia').checked;
  const jaTemAlguma = (projetoAtual.roteiro.cenas || []).some(c => Boolean(c.imagem_url));
  if (usarRef && !jaTemAlguma && fila.length > 0 && !cancelarLoteFlag) {
    const primeira = fila.shift();
    mostrarStatus('clipeCenasStatus', 'info', `🎨 Gerando Cena ${String(primeira).padStart(2, '0')} primeiro (âncora visual de consistência)...`);
    const ok = await gerarImagemCena(primeira);
    if (ok) okCount++;
    else {
      btnTodas.disabled = false;
      btnParar.style.display = 'none';
      return;
    }
  }

  while (fila.length > 0 && !cancelarLoteFlag) {
    const lote = fila.splice(0, paralelismo);
    const rotulos = lote.map(n => `#${String(n).padStart(2, '0')}`).join(', ');
    mostrarStatus('clipeCenasStatus', 'info', `🎨 Gerando em paralelo (${lote.length}x): Cenas ${rotulos} — Progresso: ${okCount}/${pendentes.length}...`);
    const resultados = await Promise.all(lote.map(n => gerarImagemCena(n)));
    resultados.forEach(ok => {
      if (ok) okCount++;
      else falhas++;
    });
    if (resultados.every(ok => !ok)) break;
  }

  btnTodas.disabled = false;
  btnParar.style.display = 'none';
  if (cancelarLoteFlag) {
    mostrarStatus('clipeCenasStatus', 'warning', `⏹️ Geração em lote interrompida após ${okCount}/${pendentes.length} imagem(ns).`);
  } else if (okCount === pendentes.length) {
    mostrarStatus('clipeCenasStatus', 'success', `🎉 Todas as ${okCount} imagens pendentes foram geradas! Revise as cenas ou clique em <strong>Gerar Vídeo do Clipe Final</strong> no Passo 3.`);
    atualizarStatusClipe();
  } else if (okCount > 0) {
    mostrarStatus('clipeCenasStatus', 'warning', `⚠️ ${okCount} imagem(ns) geradas e ${falhas} falha(s). Você pode clicar novamente em <strong>Gerar Imagens de Todas as Cenas Pendentes</strong> para tentar as restantes.`);
    atualizarStatusClipe();
  }
}

function pararGeracaoLote() {
  cancelarLoteFlag = true;
}

// =========================================================================
// PASSO 3: PRÉ-VISUALIZAÇÃO SINCRONIZADA & RENDERIZAÇÃO DO CLIPE FINAL
// =========================================================================
function tempoParaSegundos(str) {
  if (!str) return 0;
  const p = String(str).split(':').map(n => parseFloat(n.trim().replace(',', '.')) || 0);
  if (p.length === 2) return p[0] * 60 + p[1];
  if (p.length === 3) return p[0] * 3600 + p[1] * 60 + p[2];
  return p[0] || 0;
}

function obterDimensoesCanvas(formato) {
  if (formato === '9:16') return { w: 720, h: 1280 };
  if (formato === '1:1') return { w: 1024, h: 1024 };
  return { w: 1280, h: 720 };
}

function construirTimelineCenas(cenasProntas, duracaoTotal) {
  const n = cenasProntas.length;
  const items = [];
  for (let i = 0; i < n; i++) {
    const c = cenasProntas[i];
    let ini = tempoParaSegundos(c.tempo_inicio);
    let fim = tempoParaSegundos(c.tempo_fim);
    if (fim <= ini + 0.5) {
      ini = (duracaoTotal / n) * i;
      fim = (duracaoTotal / n) * (i + 1);
    }
    items.push({ cena: c, start: ini, end: fim, idx: i });
  }
  if (items.length > 0) {
    items[0].start = 0;
    for (let i = 0; i < items.length - 1; i++) {
      if (items[i].end < items[i + 1].start || items[i].end > items[i + 1].start + 1) {
        items[i].end = items[i + 1].start;
      }
    }
    items[items.length - 1].end = Math.max(duracaoTotal, items[items.length - 1].start + 2);
    const maxFim = items[items.length - 1].end;
    if (duracaoTotal > 5 && (Math.abs(maxFim - duracaoTotal) > 8 || items[items.length - 1].start >= duracaoTotal - 1)) {
      const fator = duracaoTotal / Math.max(maxFim, 1);
      items.forEach(it => {
        it.start *= fator;
        it.end *= fator;
      });
      items[items.length - 1].end = duracaoTotal;
    }
  }
  return items;
}

async function carregarImagensTimeline(cenasProntas) {
  const mapa = new Map();
  await Promise.all(cenasProntas.map(c => new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      mapa.set(c.numero, img);
      resolve();
    };
    img.onerror = () => reject(new Error(`Falha ao carregar imagem da cena ${c.numero}`));
    img.src = c.imagem_url;
  })));
  return mapa;
}

function desenharImagemCoverKenBurns(ctx, img, w, h, progress, idx, kenBurns, alpha = 1) {
  ctx.save();
  ctx.globalAlpha = alpha;
  const modo = idx % 4;
  let zoom = 1.0;
  let panX = 0;
  let panY = 0;
  if (kenBurns) {
    if (modo === 0) {
      zoom = 1.0 + 0.10 * progress;
      panX = -0.015 * progress;
    } else if (modo === 1) {
      zoom = 1.10 - 0.10 * progress;
      panX = 0.015 * (1 - progress);
    } else if (modo === 2) {
      zoom = 1.08;
      panX = -0.032 + 0.064 * progress;
      panY = -0.01 * progress;
    } else {
      zoom = 1.08;
      panX = 0.032 - 0.064 * progress;
      panY = 0.01 * (1 - progress);
    }
  }

  const imgRatio = img.width / img.height;
  const canvasRatio = w / h;
  let drawW, drawH;
  if (imgRatio > canvasRatio) {
    drawH = h * zoom;
    drawW = drawH * imgRatio;
  } else {
    drawW = w * zoom;
    drawH = drawW / imgRatio;
  }
  const dx = (w - drawW) / 2 + panX * w;
  const dy = (h - drawH) / 2 + panY * h;
  ctx.drawImage(img, dx, dy, drawW, drawH);
  ctx.restore();
}

function desenharLegendaCanvas(ctx, texto, w, h) {
  const limpo = (texto || '').trim();
  if (!limpo || limpo.toLowerCase() === '[instrumental]') return;
  ctx.save();
  const fontSize = Math.round(Math.max(20, Math.min(34, w * 0.026)));
  ctx.font = `600 ${fontSize}px "Segoe UI", system-ui, sans-serif`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';

  const maxWidth = w * 0.84;
  const palavras = limpo.split(/\s+/);
  const linhas = [];
  let atual = '';
  for (const p of palavras) {
    const teste = atual ? `${atual} ${p}` : p;
    if (ctx.measureText(teste).width > maxWidth && atual) {
      linhas.push(atual);
      atual = p;
    } else {
      atual = teste;
    }
  }
  if (atual) linhas.push(atual);
  const linhasFinais = linhas.slice(0, 2);

  const lineH = fontSize * 1.35;
  const boxH = linhasFinais.length * lineH + 22;
  const boxW = Math.min(w * 0.9, Math.max(...linhasFinais.map(l => ctx.measureText(l).width)) + 44);
  const boxX = (w - boxW) / 2;
  const boxY = h - boxH - Math.round(h * 0.055);

  ctx.fillStyle = 'rgba(8, 12, 22, 0.72)';
  ctx.beginPath();
  ctx.roundRect(boxX, boxY, boxW, boxH, 12);
  ctx.fill();

  ctx.fillStyle = '#f8fafc';
  linhasFinais.forEach((l, i) => {
    ctx.fillText(l, w / 2, boxY + 11 + lineH * (i + 0.5));
  });
  ctx.restore();
}

function desenharFrameTimeline(ctx, timeline, imgsMap, t, w, h, opts) {
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, w, h);

  let ativoIdx = timeline.findIndex(it => t >= it.start && t < it.end);
  if (ativoIdx === -1) ativoIdx = timeline.length - 1;
  const item = timeline[ativoIdx];
  const dur = Math.max(0.1, item.end - item.start);
  const prog = Math.max(0, Math.min(1, (t - item.start) / dur));

  const img = imgsMap.get(item.cena.numero);
  if (img) {
    desenharImagemCoverKenBurns(ctx, img, w, h, prog, ativoIdx, opts.kenBurns, 1);
  }

  const fadeDur = Math.min(0.65, dur * 0.25);
  if (opts.crossfade && ativoIdx < timeline.length - 1) {
    const restante = item.end - t;
    if (restante < fadeDur && restante >= 0) {
      const prox = timeline[ativoIdx + 1];
      const proxImg = imgsMap.get(prox.cena.numero);
      if (proxImg) {
        const alpha = 1 - (restante / fadeDur);
        desenharImagemCoverKenBurns(ctx, proxImg, w, h, 0, ativoIdx + 1, opts.kenBurns, alpha);
      }
    }
  }

  if (opts.legendas) {
    desenharLegendaCanvas(ctx, item.cena.trecho_letra, w, h);
  }
  return item;
}

function pararPreviewSincronizado() {
  previewAtivo = false;
  if (previewAnimId) cancelAnimationFrame(previewAnimId);
  previewAnimId = null;
  const audioEl = document.getElementById('previewAudioEl');
  if (audioEl) audioEl.pause();
  const btn = document.getElementById('btnPreviewClipe');
  if (btn) btn.textContent = '▶️ Pré-visualizar Clipe Sincronizado';
}

async function alternarPreviewSincronizado() {
  if (previewAtivo) {
    pararPreviewSincronizado();
    return;
  }
  if (!projetoAtual) return;
  const cenasProntas = (projetoAtual.roteiro.cenas || []).filter(c => Boolean(c.imagem_url));
  if (!cenasProntas.length) {
    mostrarStatus('clipeVideoStatus', 'warning', 'Gere pelo menos 1 imagem de cena no Passo 2 para pré-visualizar.');
    return;
  }
  if (!projetoAtual.audio_url) {
    mostrarStatus('clipeVideoStatus', 'error', 'Arquivo de áudio original não encontrado para este projeto.');
    return;
  }

  const formato = projetoAtual.roteiro._metadados?.formato || '16:9';
  const { w, h } = obterDimensoesCanvas(formato);
  const canvas = document.getElementById('clipCanvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');

  document.getElementById('stageCanvasWrap').style.display = 'flex';
  document.getElementById('renderProgressWrap').style.display = 'none';
  const audioEl = document.getElementById('previewAudioEl');
  audioEl.style.display = 'block';
  audioEl.src = projetoAtual.audio_url;

  const imgsMap = await carregarImagensTimeline(cenasProntas);
  await new Promise(res => {
    if (audioEl.readyState >= 1 && audioEl.duration) return res();
    audioEl.onloadedmetadata = () => res();
  });

  const timeline = construirTimelineCenas(cenasProntas, audioEl.duration || 180);
  previewAtivo = true;
  document.getElementById('btnPreviewClipe').textContent = '⏸️ Pausar Pré-visualização';
  audioEl.currentTime = 0;
  audioEl.play();

  const loop = () => {
    if (!previewAtivo) return;
    const opts = {
      kenBurns: document.getElementById('chkKenBurns').checked,
      crossfade: document.getElementById('chkCrossfade').checked,
      legendas: document.getElementById('chkLegendas').checked,
    };
    const item = desenharFrameTimeline(ctx, timeline, imgsMap, audioEl.currentTime, w, h, opts);
    document.getElementById('stageInfoText').textContent =
      `▶️ Prévia ao vivo • Cena ${String(item.cena.numero).padStart(2, '0')} (${item.cena.secao_musica}) • ${audioEl.currentTime.toFixed(1)}s / ${(audioEl.duration || 0).toFixed(1)}s`;
    if (audioEl.ended) {
      pararPreviewSincronizado();
      return;
    }
    previewAnimId = requestAnimationFrame(loop);
  };
  loop();
}

async function gerarClipeFinal() {
  if (!projetoAtual) return;
  const cenasProntas = (projetoAtual.roteiro.cenas || []).filter(c => Boolean(c.imagem_url));
  if (!cenasProntas.length) {
    mostrarStatus('clipeVideoStatus', 'warning', 'Gere as imagens das cenas no Passo 2 antes de gerar o clipe final.');
    return;
  }

  if (clipeStatusCache.ffmpeg_disponivel && !document.getElementById('chkLegendas').checked) {
    await gerarClipeFfmpeg();
  } else {
    await gerarClipeNavegador();
  }
}

async function gerarClipeFfmpeg() {
  if (!projetoAtual) return;
  pararPreviewSincronizado();
  const btn = document.getElementById('btnGerarFfmpeg');
  const btnMain = document.getElementById('btnGerarClipeFinal');
  btn.disabled = true;
  btnMain.disabled = true;
  mostrarStatus('clipeVideoStatus', 'info', '⚡ Montando videoclipe MP4 (H.264 + AAC) no servidor com FFmpeg... Aguarde alguns segundos.');

  try {
    const resp = await fetch('/api/clipe/montar-video', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projeto_id: projetoAtual.projeto_id,
        formato: projetoAtual.roteiro._metadados?.formato || '16:9',
        ken_burns: document.getElementById('chkKenBurns').checked,
      }),
    });
    const data = await resp.json();
    if (!data.sucesso) {
      mostrarStatus('clipeVideoStatus', 'error', escapeHtml(data.erro));
      return;
    }
    projetoAtual = data;
    mostrarStatus('clipeVideoStatus', 'success', '🎉 Clipe MP4 gerado e salvo no servidor com sucesso!');
    exibirVideoFinal(data.video_url);
    atualizarStatusClipe();
  } catch (e) {
    mostrarStatus('clipeVideoStatus', 'error', 'Erro ao montar MP4: ' + escapeHtml(e.message));
  } finally {
    btn.disabled = false;
    btnMain.disabled = false;
  }
}

function cancelarRenderNavegador() {
  if (renderAbortController) renderAbortController.abort();
}

async function gerarClipeNavegador() {
  if (!projetoAtual || renderAtivo) return;
  pararPreviewSincronizado();

  const cenasProntas = (projetoAtual.roteiro.cenas || []).filter(c => Boolean(c.imagem_url));
  if (!cenasProntas.length) {
    mostrarStatus('clipeVideoStatus', 'warning', 'Gere as imagens das cenas antes de gravar o clipe.');
    return;
  }
  if (!window.MediaRecorder) {
    mostrarStatus('clipeVideoStatus', 'error', 'Seu navegador não suporta MediaRecorder. Instale o FFmpeg para renderizar pelo servidor.');
    return;
  }

  renderAtivo = true;
  renderAbortController = new AbortController();
  const signal = renderAbortController.signal;

  const btnMain = document.getElementById('btnGerarClipeFinal');
  const btnCancel = document.getElementById('btnCancelarRender');
  btnMain.disabled = true;
  btnCancel.style.display = 'inline-flex';

  const formato = projetoAtual.roteiro._metadados?.formato || '16:9';
  const { w, h } = obterDimensoesCanvas(formato);
  const canvas = document.getElementById('clipCanvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');

  document.getElementById('stageCanvasWrap').style.display = 'flex';
  document.getElementById('previewAudioEl').style.display = 'none';
  document.getElementById('renderProgressWrap').style.display = 'block';
  document.getElementById('renderProgressFill').style.width = '0%';

  mostrarStatus('clipeVideoStatus', 'info', '🎬 Preparando imagens e decodificando faixa musical para gravar o clipe em HD...');

  let audioCtx = null;
  let recorder = null;
  let sourceNode = null;

  try {
    const imgsMap = await carregarImagensTimeline(cenasProntas);
    const audioResp = await fetch(projetoAtual.audio_url);
    const arrayBuf = await audioResp.arrayBuffer();

    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const audioBuffer = await audioCtx.decodeAudioData(arrayBuf);
    const duracaoTotal = audioBuffer.duration;
    const timeline = construirTimelineCenas(cenasProntas, duracaoTotal);

    const dest = audioCtx.createMediaStreamDestination();
    sourceNode = audioCtx.createBufferSource();
    sourceNode.buffer = audioBuffer;
    sourceNode.connect(dest);

    const gainMonitor = audioCtx.createGain();
    gainMonitor.gain.value = 0.25;
    sourceNode.connect(gainMonitor);
    gainMonitor.connect(audioCtx.destination);

    const canvasStream = canvas.captureStream(30);
    const combinedStream = new MediaStream([
      ...canvasStream.getVideoTracks(),
      ...dest.stream.getAudioTracks(),
    ]);

    const mimeCandidatos = [
      'video/mp4;codecs=avc1,mp4a.40.2',
      'video/webm;codecs=vp9,opus',
      'video/webm;codecs=vp8,opus',
      'video/webm',
    ];
    const mimeType = mimeCandidatos.find(m => MediaRecorder.isTypeSupported(m)) || '';
    const ext = mimeType.includes('mp4') ? 'mp4' : 'webm';

    const chunks = [];
    recorder = new MediaRecorder(combinedStream, mimeType ? { mimeType, videoBitsPerSecond: 4500000 } : undefined);
    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) chunks.push(ev.data);
    };

    const gravacaoConcluida = new Promise((resolve, reject) => {
      recorder.onstop = () => resolve(new Blob(chunks, { type: mimeType || 'video/webm' }));
      recorder.onerror = (err) => reject(err);
    });

    const opts = {
      kenBurns: document.getElementById('chkKenBurns').checked,
      crossfade: document.getElementById('chkCrossfade').checked,
      legendas: document.getElementById('chkLegendas').checked,
    };

    mostrarStatus('clipeVideoStatus', 'info', `🎥 Gravando clipe em tempo real (${Math.round(duracaoTotal)}s) com áudio, transições e efeitos... Mantenha esta aba aberta.`);

    const startCtxTime = audioCtx.currentTime + 0.05;
    recorder.start(500);
    sourceNode.start(startCtxTime);

    await new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => reject(new Error('Gravação cancelada pelo usuário.')));

      const renderFrame = () => {
        if (signal.aborted) return;
        const elapsed = Math.max(0, audioCtx.currentTime - startCtxTime);
        const item = desenharFrameTimeline(ctx, timeline, imgsMap, elapsed, w, h, opts);
        const pct = Math.min(100, Math.round((elapsed / duracaoTotal) * 100));
        document.getElementById('renderProgressFill').style.width = `${pct}%`;
        document.getElementById('stageInfoText').textContent =
          `🎥 Renderizando clipe: ${pct}% (${elapsed.toFixed(1)}s / ${duracaoTotal.toFixed(1)}s) — Cena ${String(item.cena.numero).padStart(2, '0')} (${item.cena.secao_musica})`;

        if (elapsed >= duracaoTotal) {
          resolve();
          return;
        }
        requestAnimationFrame(renderFrame);
      };
      requestAnimationFrame(renderFrame);
    });

    if (recorder.state !== 'inactive') recorder.stop();
    try { sourceNode.stop(); } catch (e) {}
    const blob = await gravacaoConcluida;

    const blobUrl = URL.createObjectURL(blob);
    exibirVideoFinal(blobUrl, `clipe_${projetoAtual.projeto_id}.${ext}`);
    mostrarStatus('clipeVideoStatus', 'info', '💾 Vídeo finalizado! Salvando arquivo na pasta do projeto...');

    const b64 = await new Promise((res) => {
      const fr = new FileReader();
      fr.onloadend = () => res(fr.result);
      fr.readAsDataURL(blob);
    });
    const saveResp = await fetch('/api/clipe/salvar-video', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ projeto_id: projetoAtual.projeto_id, ext, video_b64: b64 }),
    });
    const saveData = await saveResp.json();
    if (saveData.sucesso && saveData.video_url) {
      projetoAtual = saveData;
      exibirVideoFinal(saveData.video_url, `clipe_${projetoAtual.projeto_id}.${ext}`);
      mostrarStatus('clipeVideoStatus', 'success', `🎉 Clipe final salvo em <code>outputs/clipes/${escapeHtml(projetoAtual.projeto_id)}/clipe_final.${ext}</code>!`);
      atualizarStatusClipe();
    } else {
      mostrarStatus('clipeVideoStatus', 'success', '🎉 Clipe pronto para assistir e baixar acima!');
    }
  } catch (e) {
    if (recorder && recorder.state !== 'inactive') { try { recorder.stop(); } catch (_) {} }
    if (sourceNode) { try { sourceNode.stop(); } catch (_) {} }
    mostrarStatus('clipeVideoStatus', 'warning', escapeHtml(e.message || String(e)));
  } finally {
    if (audioCtx) { try { await audioCtx.close(); } catch (_) {} }
    renderAtivo = false;
    btnMain.disabled = false;
    btnCancel.style.display = 'none';
  }
}

function exibirVideoFinal(url, downloadName) {
  const area = document.getElementById('videoFinalArea');
  const player = document.getElementById('videoFinalPlayer');
  const dl = document.getElementById('btnDownloadVideoFinal');
  area.style.display = 'block';
  player.src = url;
  dl.href = url;
  if (downloadName) dl.download = downloadName;
  else dl.download = url.includes('.mp4') ? 'clipe_final.mp4' : 'clipe_final.webm';
}

// =========================================================================
// INICIALIZAÇÃO
// =========================================================================
document.addEventListener('DOMContentLoaded', () => {
  inicializarPresets();
  atualizarDicaMotor();
  carregarChavesLocal();
  carregarStatusEnv();
  carregarBiblioteca();
  atualizarStatusClipe();
});
