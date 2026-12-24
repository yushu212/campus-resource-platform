import { api, escapeHtml } from './api-client.js';

export function bindRecords({ $, getUser, hasPermission, button, recordCard, emptyState, timeRange }) {
  async function refreshReservations() {
    try {
      const rows = await api('/api/v1/reservations');
      const active = rows.filter((row) => ['confirmed', 'checked_in'].includes(row.status)).length;
      $('#reservation-list').innerHTML = rows.length ? rows.map((row) => {
        let actions = '';
        if (row.status === 'confirmed') {
          actions = button('签到地点', 'room-info', row.id)
            + button('输入屏幕今日码', 'check-in', row.id)
            + button('取消预约', 'cancel-reservation', row.id, '', true);
        }
        if (hasPermission('reservation:create') && row.user_id === getUser().id) actions += button('再次预约原座', 'reuse-reservation', row.id);
        const meta = `${escapeHtml(row.id)} · ${escapeHtml(row.seat_id)} · ${escapeHtml(row.room_name)}`;
        return recordCard({
          title: `座位 ${row.seat_label} · ${timeRange(row.start_at, row.end_at)}`,
          meta,
          middle: `${row.duration_hours} 小时${row.violation ? ' · 违约记录' : ''}`,
          status: row.status,
          actions,
        });
      }).join('') : emptyState('还没有预约记录。');
      if ($('#booking-count')) $('#booking-count').textContent = String(active);
    } catch (error) { $('#reservation-list').innerHTML = emptyState(error.message); }
  }

  return refreshReservations;
}
