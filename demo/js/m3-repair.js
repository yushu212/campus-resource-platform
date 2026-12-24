// Filter only the records already authorized by the server.
const levels = { urgent: '紧急', high: '较高', normal: '普通', low: '较低' };
const states = ['submitted', 'assigned', 'in_repair', 'resolved', 'accepted', 'cancelled'];

export function filterOrders(list, rows, stateNames) {
  const heading = list.previousElementSibling;
  let filters = heading.previousElementSibling?.matches('.repair-filters')
    ? heading.previousElementSibling : null;
  if (!filters) {
    filters = document.createElement('div');
    filters.className = 'repair-filters';
    heading.before(filters);
    const options = [
      ['全部状态', states.map(key => [key, stateNames[key]])],
      ['全部等级', Object.entries(levels)],
      ['全部位置', [['seat', '座位'], ['room', '整室']]],
    ];
    for (const [label, choices] of options) {
      const select = document.createElement('select');
      select.setAttribute('aria-label', label);
      select.add(new Option(label, ''));
      choices.forEach(([value, text]) => select.add(new Option(text, value)));
      filters.append(select);
    }
  }
  const [state, severity, scope] = [...filters.children].map(el => el.value);
  return rows.filter(row => (!state || row.status === state)
    && (!severity || row.severity === severity)
    && (!scope || (row.seat_id ? 'seat' : 'room') === scope));
}

export function deadline(row) {
  const label = levels[row.severity] || '未知';
  if (!['submitted', 'assigned', 'in_repair'].includes(row.status)) return label;
  // Use server time remaining so the browser's timezone cannot shift the SLA.
  const end = Date.now() + Number(row.remaining_seconds) * 1000;
  return `${label} <span class="record-status" data-deadline="${end}"></span>${row.escalation_sent ? ' 已升级' : ''}`;
}

export function updateTimers() {
  document.querySelectorAll('[data-deadline]').forEach(node => {
    const ms = Number(node.dataset.deadline) - Date.now();
    const minutes = Math.ceil(Math.abs(ms) / 60000);
    node.classList.toggle('warning', ms <= 0);
    node.textContent = `${ms > 0 ? '剩余' : '超时'} ${Math.floor(minutes / 60)}小时${minutes % 60}分`;
  });
}
