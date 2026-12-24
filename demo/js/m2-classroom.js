import { api, escapeHtml } from './api-client.js';

export function bindRecords({ $, getUser, hasPermission, button, recordCard, emptyState, timeRange }) {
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
        ).join('；') || '等待审批';
        return recordCard({
          title: `${row.room_name} · ${timeRange(row.start_at, row.end_at)}`,
          meta: `${escapeHtml(row.id)} · 申请人 ${escapeHtml(row.applicant_name)} · ${escapeHtml(row.purpose)}`,
          middle: approvals,
          status: row.status,
          actions,
        });
      }).join('') : emptyState(pendingOnly ? '当前没有待审批申请。' : '还没有教室申请记录。');
    } catch (error) { $(container).innerHTML = emptyState(error.message); }
  }

  return refreshApplications;
}
