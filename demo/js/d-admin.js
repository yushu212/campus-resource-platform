import { api, jsonOptions, escapeHtml } from './api-client.js';

const $ = selector => document.querySelector(selector);
const percent = row => row.utilization_pct == null ? '—' : row.utilization_pct + '%';
const hours = minutes => (minutes / 60).toLocaleString('zh-CN', {maximumFractionDigits: 2});

function chart(data) {
  const { summary, hourly, rooms } = data;
  const bars = hourly.map(row => {
    const label = row.hour + ' 点 · ' + (row.utilization_pct == null ? '无可用座位' : percent(row));
    return `<div class="usage-column" data-tip="${label}" tabindex="0" aria-label="${label}">
      <div class="usage-track ${row.utilization_pct == null ? 'off' : ''}">
        <div style="height:${row.utilization_pct ?? 0}%"></div>
      </div>
      <small>${row.hour % 3 === 0 ? String(row.hour).padStart(2, '0') : ''}</small>
    </div>`;
  }).join('');
  const rows = rooms.map(row => `<li>
    <span>${escapeHtml(row.name)} <small>· ${row.seats} 座</small></span>
    <div class="usage-meter"><div style="width:${row.utilization_pct ?? 0}%"></div></div>
    <b>${percent(row)}</b>
  </li>`).join('');
  return `<div class="usage-body">
      <div class="usage-total">
        <strong>${percent(summary)}</strong>
        <span>${summary.available_minutes ? '已约 ' + hours(summary.booked_minutes) + ' / 可用 ' + hours(summary.available_minutes) + ' 座时' : '当日无可用座时'}</span>
        <span>维修占用 ${hours(summary.maintenance_minutes)} 座时</span>
      </div>
      <div class="usage-chart" aria-label="逐小时预约利用率">${bars}</div>
    </div>
    <ul class="usage-rooms">${rows || '<li>暂无启用的空间</li>'}</ul>`;
}

export function bindAdmin({ loadDirectory, refreshAdmin, showMessage }) {
  const day = $('#analytics-date'), filter = $('#analytics-room'), result = $('#analytics-result');
  const room = $('#resource-room'), seat = $('#resource-seat'), toggle = $('#resource-toggle');
  let resources = [], request = 0, revision = 0;
  async function refreshChart() {
    const version = ++request;
    const query = new URLSearchParams();
    if (day.value) query.set('date', day.value);
    if (filter.value) query.set('room_id', filter.value);
    result.setAttribute('aria-busy', 'true');
    try {
      const data = await api('/api/v1/admin/analytics?' + query);
      if (version !== request) return;
      const selected = filter.value;
      day.value = data.date;
      filter.replaceChildren(new Option('全部空间', ''), ...data.options.map(r => new Option(r.name, r.id)));
      filter.value = selected;
      result.innerHTML = chart(data);
    } catch (error) {
      if (version === request) result.textContent = error.message;
    } finally {
      if (version === request) result.removeAttribute('aria-busy');
    }
  }
  const label = item => item.name + (item.active ? '' : '（已停用）');
  const selectedRoom = () => resources.find(r => r.id === room.value);
  const selectedItem = () => seat.value ? selectedRoom()?.seats.find(s => s.id === seat.value) : selectedRoom();
  function updateButton() {
    const item = selectedItem();
    toggle.disabled = !item;
    toggle.textContent = (item?.active ? '停用' : '启用') + (seat.value ? '座位' : '空间');
  }
  function updateSeats() {
    seat.replaceChildren(new Option('整个空间', ''),
      ...(selectedRoom()?.seats || []).map(s => new Option(label(s), s.id)));
    updateButton();
  }
  async function refreshResources() {
    const version = ++revision;
    toggle.disabled = true;
    try {
      const data = await api('/api/v1/admin/resources');
      if (version !== revision) return;
      const oldRoom = room.value, oldSeat = seat.value;
      resources = data;
      room.replaceChildren(...data.map(r => new Option(label(r), r.id)));
      if (data.some(r => r.id === oldRoom)) room.value = oldRoom;
      updateSeats();
      if (selectedRoom()?.seats.some(s => s.id === oldSeat)) seat.value = oldSeat;
      updateButton();
    } catch (error) {
      if (version === revision) showMessage(error.message);
    }
  }
  day.onchange = filter.onchange = refreshChart;
  room.onchange = updateSeats;
  seat.onchange = updateButton;
  toggle.onclick = async () => {
    const item = selectedItem();
    if (!item || !window.confirm('确认' + toggle.textContent + '「' + item.name + '」？')) return;
    toggle.disabled = true;
    const path = '/api/v1/admin/' + (seat.value ? 'seats/' : 'rooms/') + encodeURIComponent(item.id);
    try {
      await api(path + '/active', jsonOptions('PATCH', { active: !item.active }));
      if (item.id === filter.value && !seat.value) filter.value = '';
      showMessage(item.name + (item.active ? ' 已停用' : ' 已启用'));
      await loadDirectory();
      await refreshAdmin();
    } catch (error) {
      showMessage(error.message);
      await refreshResources();
    }
  };
  return {
    refresh(read, manage) {
      $('#analytics').hidden = !read;
      $('#resource-switch').hidden = !manage;
      if (read) refreshChart();
      if (manage) refreshResources();
    },
    reset() {
      request++;
      revision++;
      resources = [];
      result.replaceChildren();
      for (const select of [room, seat, filter]) select.replaceChildren();
      day.value = '';
      $('#resource-switch').open = false;
    },
  };
}
