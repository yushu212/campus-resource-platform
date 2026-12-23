// M1 Study-Seat Frontend Module: socket-type filtering, advance-day horizon, and QR scan check-in.

const PENDING_QR_STORAGE_KEY = 'campus-pending-qr-checkin';

function localDateString(date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function escapeText(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  })[ch]);
}

function captureUrlQrParams() {
  const params = new URLSearchParams(window.location.search);
  const roomId = (params.get('checkin_room') || '').trim();
  const code = (params.get('code') || '').trim();
  if (!roomId || !code) return;
  try {
    window.sessionStorage.setItem(PENDING_QR_STORAGE_KEY, JSON.stringify({ roomId, code }));
  } catch {
    // Ignore private-browsing storage restrictions; keep in-memory fallback below.
    window.__pendingQrCheckin = { roomId, code };
  }
  // Immediately scrub daily dynamic code from URL bar to avoid browser-history leakage.
  params.delete('checkin_room');
  params.delete('code');
  const cleanSearch = params.toString();
  const cleanUrl = `${window.location.pathname}${cleanSearch ? `?${cleanSearch}` : ''}${window.location.hash}`;
  window.history.replaceState({}, document.title, cleanUrl);
}

function readPendingQr() {
  try {
    const raw = window.sessionStorage.getItem(PENDING_QR_STORAGE_KEY);
    if (raw) return JSON.parse(raw);
  } catch {
    /* fallback */
  }
  return window.__pendingQrCheckin || null;
}

function clearPendingQr() {
  try {
    window.sessionStorage.removeItem(PENDING_QR_STORAGE_KEY);
  } catch {
    /* ignore */
  }
  delete window.__pendingQrCheckin;
}

captureUrlQrParams();

const CampusM1 = {
  maxAdvanceDays: 7,

  applyPublicSettings(settings = {}) {
    const hours = Number(settings.max_booking_hours || 4);
    const advanceDays = Number(settings.max_advance_days || 7);
    this.maxAdvanceDays = advanceDays;
    const hint = document.querySelector('#booking-duration-hint');
    if (hint) {
      hint.textContent = `每次最多 ${hours} 小时 · 最多提前 ${advanceDays} 天 · 整点开始`;
    }
    const dateInput = document.querySelector('#seat-date');
    if (dateInput) {
      const today = new Date();
      const maxDate = new Date(today);
      maxDate.setDate(maxDate.getDate() + advanceDays);
      dateInput.min = localDateString(today);
      dateInput.max = localDateString(maxDate);
      if (dateInput.value && dateInput.value > dateInput.max) {
        dateInput.value = dateInput.max;
      } else if (dateInput.value && dateInput.value < dateInput.min) {
        dateInput.value = dateInput.min;
      }
    }
  },

  populateAdminAdvanceSetting(settings = {}) {
    const select = document.querySelector('#max-advance-days');
    if (!select) return;
    const advanceDays = Number(settings.max_advance_days || 7);
    select.innerHTML = Array.from({ length: 30 }, (_, idx) => idx + 1)
      .map((days) => `<option value="${days}">${days} 天</option>`)
      .join('');
    select.value = String(advanceDays);
  },

  augmentSeatQuery(query) {
    const powerSelect = document.querySelector('#seat-power-type');
    const powerValue = powerSelect ? powerSelect.value : '';
    if (powerValue === 'any') {
      query.set('has_power', 'true');
      query.delete('power_type');
    } else if (powerValue === 'fixed' || powerValue === 'track' || powerValue === 'none') {
      query.set('power_type', powerValue);
      query.delete('has_power');
    }
    const accessibleCheck = document.querySelector('#seat-accessible');
    if (accessibleCheck?.checked) {
      query.set('accessible', 'true');
    }
    return query;
  },

  resetFiltersForReuse() {
    const powerSelect = document.querySelector('#seat-power-type');
    if (powerSelect) powerSelect.value = '';
    const accessibleCheck = document.querySelector('#seat-accessible');
    if (accessibleCheck) accessibleCheck.checked = false;
  },

  formatSeatTags(seat) {
    const tags = [];
    if (seat.power_type === 'fixed') tags.push('固定插座');
    else if (seat.power_type === 'track') tags.push('导轨插座');
    else if (seat.has_power) tags.push('电源');
    if (seat.accessible) tags.push('无障碍');
    return tags;
  },

  renderQrBanner({ user, rooms = [], api, showMessage, onCheckedIn }) {
    const banner = document.querySelector('#qr-checkin-banner');
    if (!banner) return;
    const pending = readPendingQr();
    const perms = user?.permissions || [];
    const canCheckIn = perms.includes('*') || perms.includes('reservation:checkin');
    if (!user || !canCheckIn || !pending?.roomId || !pending?.code) {
      banner.hidden = true;
      banner.innerHTML = '';
      return;
    }
    const matchedRoom = rooms.find((room) => room.id === pending.roomId);
    const roomLabel = matchedRoom ? `${matchedRoom.name}（${pending.roomId}）` : pending.roomId;
    banner.hidden = false;
    banner.innerHTML = `
      <div class="qr-banner-text">
        <strong>已识别现场扫码签到</strong>
        <span>自习空间：${escapeText(roomLabel)} · 点击右侧按钮即可一键核验当前预约</span>
      </div>
      <div class="qr-banner-actions">
        <button id="confirm-qr-checkin" class="primary-button" type="button">立即扫码签到</button>
        <button id="dismiss-qr-checkin" class="quiet-button" type="button">忽略</button>
      </div>
    `;
    banner.querySelector('#confirm-qr-checkin')?.addEventListener('click', async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      try {
        const reservation = await api('/api/v1/reservations/qr-check-in', {
          method: 'POST',
          body: JSON.stringify({ room_id: pending.roomId, code: pending.code }),
        });
        clearPendingQr();
        banner.hidden = true;
        banner.innerHTML = '';
        showMessage(`扫码签到成功：座位 ${reservation.seat_label || reservation.seat_id}`);
        if (onCheckedIn) await onCheckedIn();
      } catch (error) {
        btn.disabled = false;
        showMessage(error.message);
        if (onCheckedIn) await onCheckedIn();
      }
    });
    banner.querySelector('#dismiss-qr-checkin')?.addEventListener('click', () => {
      clearPendingQr();
      banner.hidden = true;
      banner.innerHTML = '';
    });
  },
};

window.CampusM1 = CampusM1;
export default CampusM1;
