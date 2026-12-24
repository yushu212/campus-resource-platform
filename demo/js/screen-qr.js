// M1 study-room physical screen controller: renders both daily code and scannable SVG QR code.

const $ = (selector) => document.querySelector(selector);
const roomId = new URLSearchParams(window.location.search).get('room_id') || '';
const tokenKey = `campus-screen-token:${roomId}`;
const form = $('#token-form');
const codePanel = $('#code-panel');

function setStatusMessage(text) {
  const el = $('#screen-message');
  if (el) el.textContent = text;
}

function renderSafeSvg(container, svgMarkup) {
  if (!container) return;
  container.textContent = '';
  if (!svgMarkup) return;
  const parsed = new DOMParser().parseFromString(svgMarkup, 'image/svg+xml');
  const svgEl = parsed.documentElement;
  if (!svgEl || svgEl.nodeName.toLowerCase() !== 'svg') return;
  // Strip any unexpected script/event attributes defensively
  svgEl.querySelectorAll('script, foreignObject').forEach((node) => node.remove());
  container.appendChild(document.importNode(svgEl, true));
}

async function refreshCode() {
  const token = window.localStorage.getItem(tokenKey);
  if (!roomId || !token) {
    form.hidden = false;
    $('#change-token').hidden = true;
    codePanel.hidden = true;
    setStatusMessage(
      roomId ? '输入管理员为这间自习室配置的屏幕令牌。' : '链接缺少 room_id，请联系管理员。',
    );
    return;
  }
  try {
    const query = new URLSearchParams({ origin: window.location.origin });
    const response = await fetch(
      `/api/v1/rooms/${encodeURIComponent(roomId)}/screen-code?${query}`,
      {
        headers: { Authorization: `Bearer ${token}` },
        cache: 'no-store',
      },
    );
    const body = await response.json();
    if (!response.ok) throw new Error(body.detail || '屏幕令牌无效');
    $('#room-name').textContent = body.room_name;
    $('#screen-date').textContent = `日期：${body.date}`;
    $('#daily-code').textContent = body.code;
    $('#expires-at').textContent = `今日动态码与二维码有效至 ${body.expires_at}`;
    renderSafeSvg($('#screen-qr-svg'), body.qr_svg);
    const previewLink = $('#qr-jump-preview');
    if (previewLink && body.checkin_path) {
      previewLink.href = body.checkin_path;
      previewLink.hidden = false;
    }
    form.hidden = true;
    $('#change-token').hidden = false;
    codePanel.hidden = false;
    setStatusMessage('屏幕连接正常 · 支持 Web 输码或手机扫码签到');
  } catch (error) {
    codePanel.hidden = true;
    form.hidden = false;
    $('#change-token').hidden = true;
    setStatusMessage(error.message);
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  window.localStorage.setItem(tokenKey, $('#screen-token').value.trim());
  $('#screen-token').value = '';
  await refreshCode();
});

$('#change-token').addEventListener('click', () => {
  window.localStorage.removeItem(tokenKey);
  refreshCode();
});

refreshCode();
const refreshTimer = window.setInterval(refreshCode, 60_000);
window.addEventListener('pagehide', () => window.clearInterval(refreshTimer));
