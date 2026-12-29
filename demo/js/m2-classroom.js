import { api, escapeHtml, jsonOptions } from './api-client.js';

export function bindRecords({ $, getUser, hasPermission, button, recordCard, emptyState, showMessage, timeRange }) {
  async function refreshApplications(container = '#classroom-list', pendingOnly = false) {
    if (!getUser()) return;
    try {
      const rows = await api('/api/v1/classroom-applications');
      const visible = pendingOnly ? rows.filter((row) => row.status === 'pending') : rows;
      $(container).innerHTML = visible.length ? visible.map((row) => {
        let actions = '';
        if ((hasPermission('classroom:manage_all')
          || (row.applicant_id === getUser().id && hasPermission('classroom:cancel_own')))
          && (row.status === 'pending' || row.status === 'approved')) {
          actions += button('取消申请', 'cancel-application', row.id, '', true);
        }
        const stageAllowed = hasPermission('classroom:approve:any')
          || hasPermission(`classroom:approve:${row.current_stage}`);
        if (pendingOnly && row.status === 'pending' && hasPermission('classroom:approve') && stageAllowed) {
          actions += button('通过', 'approve-application', row.id)
            + button('驳回', 'reject-application', row.id, '', true);
        }
        const approvals = row.approvals.map((item) =>
          `第${item.stage}级${item.decision === 'approve' ? '通过' : '驳回'}（${escapeHtml(item.approver_name)}）`,
        ).join('；');
        const statusLabels = { approved: '已通过', rejected: '已驳回', expired: '已超时撤销', cancelled: '已取消' };
        const progress = row.status === 'pending'
          ? `当前第${row.current_stage}级审批 · 截止 ${escapeHtml(row.timeout_at.replace('T', ' '))}`
          : `审批结束：${statusLabels[row.status] || escapeHtml(row.status)}`;
        return recordCard({
          title: `${row.room_name} · ${timeRange ? timeRange(row.start_at, row.end_at) : `${row.start_at}–${row.end_at}`}`,
          meta: `${escapeHtml(row.id)} · 申请人 ${escapeHtml(row.applicant_name)} · ${escapeHtml(row.purpose)} · ${row.attendee_count} 人`,
          middle: `${progress}${approvals ? `；${approvals}` : ''}`,
          status: row.status,
          actions,
        });
      }).join('') : emptyState(pendingOnly ? '当前没有待审批申请。' : '还没有教室申请记录。');
    } catch (error) { $(container).innerHTML = emptyState(error.message); }
  }

  async function refreshAppeals() {
    const form = $('#violation-appeal-form');
    const list = $('#violation-appeal-list');
    const reviewList = $('#appeal-review-list');
    if (!getUser()) return;
    if (hasPermission('classroom:appeal_review')) {
      form.hidden = true;
      try {
        const appeals = await api('/api/v1/violation-appeals');
        const pending = appeals.filter((appeal) => appeal.status === 'pending');
        reviewList.innerHTML = pending.length ? pending.map((appeal) => recordCard({
          title: `申诉 ${appeal.id} · ${appeal.applicant_name}`,
          meta: `预约 ${escapeHtml(appeal.reservation_id)} · ${escapeHtml(appeal.reason)}`,
          middle: '复核通过会解除该预约的违约记录。',
          status: 'pending',
          actions: button('通过申诉', 'approve-appeal', appeal.id)
            + button('驳回', 'reject-appeal', appeal.id, '', true),
        })).join('') : emptyState('当前没有待复核申诉。');
        list.innerHTML = '';
      } catch (error) { reviewList.innerHTML = emptyState(error.message); }
      return;
    }
    reviewList.innerHTML = '';
    if (!hasPermission('reservation:appeal_own')) {
      form.hidden = true;
      return;
    }
    try {
      const [reservations, appeals] = await Promise.all([
        api('/api/v1/reservations'), api('/api/v1/violation-appeals'),
      ]);
      const alreadyAppealed = new Set(appeals.map((appeal) => appeal.reservation_id));
      const eligible = reservations.filter((row) => row.violation && !alreadyAppealed.has(row.id));
      $('#appeal-reservation').innerHTML = eligible.map((row) =>
        `<option value="${escapeHtml(row.id)}">${escapeHtml(row.id)} · ${escapeHtml(row.seat_id)} · ${escapeHtml(row.start_at)}</option>`,
      ).join('');
      form.hidden = eligible.length === 0;
      list.innerHTML = appeals.length ? appeals.map((appeal) => recordCard({
        title: `预约 ${appeal.reservation_id} · 申诉 ${appeal.id}`,
        meta: escapeHtml(appeal.reason),
        middle: escapeHtml(appeal.comment || (appeal.status === 'pending' ? '等待复核' : '复核已完成')),
        status: appeal.status,
        statusLabel: { pending: '待复核', approved: '已撤销该次违约', rejected: '未通过' }[appeal.status] || appeal.status,
      })).join('') : (eligible.length ? '' : emptyState('没有可申诉的违约记录。'));
    } catch (error) { list.innerHTML = emptyState(error.message); }
  }

  async function refreshM2(container, pendingOnly) {
    await Promise.all([refreshApplications(container, pendingOnly), refreshAppeals()]);
  }

  $('#violation-appeal-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      const reservationId = $('#appeal-reservation').value;
      await api(`/api/v1/reservations/${encodeURIComponent(reservationId)}/violation-appeals`, jsonOptions('POST', {
        reason: $('#appeal-reason').value.trim(),
      }));
      event.target.reset();
      showMessage('违约申诉已提交，等待人工复核。');
      await refreshM2();
    } catch (error) { showMessage(error.message); }
  });

  $('#appeal-review-list').addEventListener('click', async (event) => {
    const target = event.target.closest('[data-action="approve-appeal"], [data-action="reject-appeal"]');
    if (!target) return;
    const decision = target.dataset.action === 'approve-appeal' ? 'approve' : 'reject';
    const comment = window.prompt(decision === 'approve' ? '填写复核说明（可留空）：' : '填写驳回原因：');
    if (comment === null) return;
    if (decision === 'reject' && !comment.trim()) return;
    try {
      await api(`/api/v1/violation-appeals/${encodeURIComponent(target.dataset.id)}/decision`, jsonOptions('POST', { decision, comment }));
      showMessage(decision === 'approve' ? '申诉已通过，违约记录已解除。' : '申诉已驳回。');
      await refreshM2();
    } catch (error) { showMessage(error.message); }
  });

  return refreshM2;
}
