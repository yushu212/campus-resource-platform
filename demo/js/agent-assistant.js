/**
 * Member F — Web Agent Assistant Confirmation Panel & Guardrail Sandbox.
 *
 * Self-contained ES Module that connects exclusively to public /api/v1/* and
 * /api/v1/agent/* endpoints:
 * - Displays pending two-stage write summaries (from DSH sessions or sandbox)
 *   for explicit human confirmation or rejection.
 * - Demonstrates ambiguity detection (refusing to guess missing slots) and
 *   two-stage preview -> confirm verification against the live backend.
 */

const ACTION_LABELS = {
  reserve_seat: '预约自习座位',
  submit_room_application: '提交整教室申请',
  report_fault: '提交物业报修',
  cancel_reservation: '取消座位预约',
  cancel_classroom_application: '取消教室申请',
  cancel_work_order: '取消物业报修',
};

const STATUS_LABELS = {
  pending: '待人工确认',
  executed: '已确认执行',
  cancelled: '已拒绝取消',
  expired: '已过期失效',
};

const QUICK_AMBIGUOUS_PROMPTS = [
  '帮我约个自习座位',
  '帮我约间明天下午的教室',
  '图书馆座位电源坏了帮我报修',
  '帮我取消之前的预约',
];

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  })[ch]);
}

function localDate(date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

async function apiRequest(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body !== undefined && !headers.has('content-type')) {
    headers.set('content-type', 'application/json');
  }
  const response = await fetch(path, { credentials: 'same-origin', ...options, headers });
  if (response.status === 204) return null;
  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = text;
    }
  }
  if (!response.ok) {
    const detail = payload?.detail;
    const message = typeof detail === 'string'
      ? detail
      : (detail?.message || (detail ? JSON.stringify(detail) : `请求失败（HTTP ${response.status}）`));
    const error = new Error(message);
    error.detail = detail;
    error.status = response.status;
    throw error;
  }
  return payload;
}

/**
 * Deterministic client-side ambiguity check mirroring the DSH Tool Schema guardrails.
 * Demonstrates why incomplete natural-language prompts must trigger clarification
 * rather than guessing default dates, rooms, or times.
 */
export function analyzeIntentAmbiguity(rawPrompt) {
  const text = String(rawPrompt || '').trim();
  if (!text) {
    return {
      intent: 'unknown',
      missing: ['明确业务意图（预约座位 / 申请教室 / 报修 / 取消单据）'],
      question: '请告诉我您希望办理哪项业务，并提供具体的日期、整点时段及目标空间或单号。',
    };
  }

  const hasDate = /\d{4}-\d{2}-\d{2}/.test(text);
  const hasWholeHour = /\b([01]?\d|2[0-3]):00\b/.test(text);
  const hasDuration = /(\d+)\s*(小时|h|H)/.test(text);
  const hasSeatId = /\b[A-Z]\d{2,3}\b|\b[A-Z]\d{3}-\d{2}\b/.test(text);
  const hasRoomId = /\b(LIB-\d+|C\d{3}|[A-Z]{2,5}-\d+)\b/.test(text);
  const hasRecordId = /\b(RSV|ROOM|WO)-[A-Z0-9]{6,}\b/.test(text);

  if (text.includes('取消')) {
    const missing = [];
    if (!hasRecordId) missing.push('具体业务单号（如 RSV-... / ROOM-... / WO-...）');
    return {
      intent: '取消单据',
      missing,
      question: missing.length
        ? '您想取消哪一条单据？请先通过查询接口核对单号并明确指定要取消的单号，我不会自行猜测取消对象。'
        : '必填参数齐全，可调用 campus_preview_write 生成取消待确认摘要单。',
    };
  }

  if (text.includes('报修') || text.includes('坏') || text.includes('故障')) {
    const missing = [];
    if (!hasSeatId && !hasRoomId) missing.push('精确报修位置（单个座位编号或单个房间编号，二选一）');
    if (text.length < 18) missing.push('详细故障现象描述（至少 10 个字）');
    return {
      intent: '提交物业报修 (report_fault)',
      missing,
      question: missing.length
        ? `提交报修前还缺少：${missing.join('、')}。请补充精确座位号或房间号及故障现象，禁止猜测位置。`
        : '必填参数齐全，可调用 campus_preview_write 生成报修待确认摘要单。',
    };
  }

  if (text.includes('教室')) {
    const missing = [];
    if (!hasRoomId) missing.push('教室编号（可先调用 campus_list_rooms 获取开放教室列表）');
    if (!hasDate) missing.push('明确日期（YYYY-MM-DD，不能用“明天/下午”代替）');
    if (!hasWholeHour) missing.push('明确整点起止时间（HH:00 至 HH:00）');
    if (!/(用途|研讨|开会|答辩|活动|讲座|课程)/.test(text)) missing.push('申请用途说明（至少 5 个字）');
    return {
      intent: '提交整教室申请 (submit_room_application)',
      missing,
      question: missing.length
        ? `整教室申请缺少必填项：${missing.join('、')}。请先提供明确信息（我会先查开放教室目录供您选择，不会自行脑补教室或时段）。`
        : '必填参数齐全，可调用 campus_preview_write 生成整教室申请待确认摘要单。',
    };
  }

  const missing = [];
  if (!hasDate) missing.push('明确日期（YYYY-MM-DD）');
  if (!hasWholeHour) missing.push('整点开始时间（HH:00）');
  if (!hasDuration) missing.push('预约时长（1 到系统上限的整数小时）');
  if (!hasSeatId) missing.push('具体座位编号（先按条件调用 campus_search_seats 查询后由您选座）');
  return {
    intent: '预约自习座位 (reserve_seat)',
    missing,
    question: missing.length
      ? `预约座位缺少必填项：${missing.join('、')}。请告知明确日期、整点开始时间和时长，我再帮您查座并生成待确认摘要。`
      : '必填参数齐全，可调用 campus_preview_write 生成预约待确认摘要单。',
  };
}

class AgentAssistantController {
  constructor() {
    this.isOpen = false;
    this.activeTab = 'pending';
    this.capabilities = null;
    this.actions = [];
    this.rooms = [];
    this.pollTimer = null;
    this.activeUserSignature = '';

    this.mountToggleButton();
    this.mountDrawer();
    this.bindObservers();
  }

  mountToggleButton() {
    const headerUser = document.querySelector('#header-user');
    const logoutBtn = document.querySelector('#logout-button');
    if (!headerUser || document.querySelector('#agent-drawer-toggle')) return;

    const btn = document.createElement('button');
    btn.id = 'agent-drawer-toggle';
    btn.type = 'button';
    btn.className = 'agent-toggle-button';
    btn.innerHTML = '<span>智能助手确认台</span><span id="agent-pending-badge" class="agent-badge" hidden>0</span>';
    btn.addEventListener('click', () => this.open());
    headerUser.insertBefore(btn, logoutBtn || null);
    this.toggleButton = btn;
    this.pendingBadge = btn.querySelector('#agent-pending-badge');
  }

  mountDrawer() {
    if (document.querySelector('#agent-assistant-drawer')) return;
    const backdrop = document.createElement('div');
    backdrop.id = 'agent-drawer-backdrop';
    backdrop.className = 'agent-backdrop';
    backdrop.hidden = true;
    backdrop.addEventListener('click', () => this.close());

    const drawer = document.createElement('aside');
    drawer.id = 'agent-assistant-drawer';
    drawer.className = 'agent-drawer';
    drawer.setAttribute('aria-label', '智能助手待确认摘要台');
    drawer.hidden = true;

    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    const tomorrowStr = localDate(tomorrow);

    drawer.innerHTML = `
      <div class="agent-drawer-header">
        <div>
          <p class="eyebrow">OPTIONAL DSH AGENT · TWO-STAGE GUARDRAIL</p>
          <h2>智能助手待确认台</h2>
          <p class="agent-subtitle">仅调用公开 <code>/api/v1/*</code> · 先预览摘要，人工明确同意后才落库</p>
        </div>
        <div class="agent-header-actions">
          <button type="button" id="agent-refresh-btn" class="quiet-button">刷新</button>
          <button type="button" id="agent-close-btn" class="quiet-button" aria-label="关闭确认台">关闭</button>
        </div>
      </div>

      <div class="agent-tabs" role="tablist">
        <button type="button" class="agent-tab active" data-agent-tab="pending">待确认摘要单 <span id="agent-tab-count"></span></button>
        <button type="button" class="agent-tab" data-agent-tab="sandbox">意图追问与联调</button>
      </div>

      <div id="agent-feedback" class="agent-feedback" role="status" aria-live="polite" hidden></div>

      <div class="agent-drawer-body">
        <section id="agent-panel-pending" class="agent-panel">
          <div class="agent-guardrail-banner">
            <strong>两阶段人类确认护栏（5 分钟有效）</strong>
            <span>来自 DSH 自然语言会话或下方联调台的所有写操作，必须先核对摘要再点「确认执行」；服务端会在确认时重新校验权限、时效与冲突。</span>
          </div>
          <h3 class="agent-section-heading">待您确认的操作</h3>
          <div id="agent-pending-list" class="agent-card-list"></div>
          <h3 class="agent-section-heading">历史操作记录</h3>
          <div id="agent-history-list" class="agent-card-list"></div>
        </section>

        <section id="agent-panel-sandbox" class="agent-panel" hidden>
          <div class="agent-box">
            <h3>1. 模糊请求防瞎猜检验（Schema 护栏演示）</h3>
            <p class="agent-hint">点击示例或输入一句不完整请求，验证系统如何拒绝脑补默认日期/房间并强制反问澄清。</p>
            <div class="agent-chip-row">
              ${QUICK_AMBIGUOUS_PROMPTS.map((text) => `<button type="button" class="agent-chip" data-sample-prompt="${escapeHtml(text)}">${escapeHtml(text)}</button>`).join('')}
            </div>
            <div class="agent-inline-input">
              <input id="agent-ambiguity-input" type="text" placeholder="例如：帮我约间明天下午的教室">
              <button type="button" id="agent-ambiguity-check" class="quiet-button">检验</button>
            </div>
            <div id="agent-ambiguity-result" class="agent-clarify-box" hidden></div>
          </div>

          <div class="agent-box">
            <h3>2. 发起两阶段 Preview 联调（不直接写业务库）</h3>
            <p id="agent-rbac-summary" class="agent-hint">正在读取当前账号的 Agent 权限契约…</p>
            <form id="agent-preview-form" class="agent-form">
              <label>操作类型
                <select id="agent-action-type">
                  <option value="reserve_seat">预约自习座位 (reserve_seat)</option>
                  <option value="submit_room_application">提交整教室申请 (submit_room_application)</option>
                  <option value="report_fault">提交物业报修 (report_fault)</option>
                  <option value="cancel_reservation">取消座位预约 (cancel_reservation)</option>
                  <option value="cancel_classroom_application">取消教室申请 (cancel_classroom_application)</option>
                  <option value="cancel_work_order">取消物业报修 (cancel_work_order)</option>
                </select>
              </label>

              <div id="agent-fields-reserve_seat" class="agent-field-group">
                <label>座位编号<input id="agent-seat-id" value="A01" placeholder="如 A01"></label>
                <div class="two-fields">
                  <label>日期<input id="agent-seat-date" type="date" value="${tomorrowStr}"></label>
                  <label>整点开始<input id="agent-seat-hour" type="time" value="14:00" step="3600"></label>
                </div>
                <label>预约时长（小时）<input id="agent-seat-hours" type="number" min="1" max="24" value="1"></label>
              </div>

              <div id="agent-fields-submit_room_application" class="agent-field-group" hidden>
                <label>目标教室<select id="agent-room-id"></select></label>
                <div class="two-fields">
                  <label>开始时间<input id="agent-room-start" type="datetime-local" step="3600" value="${tomorrowStr}T14:00"></label>
                  <label>结束时间<input id="agent-room-end" type="datetime-local" step="3600" value="${tomorrowStr}T15:00"></label>
                </div>
                <label>申请用途（至少 5 字）<input id="agent-room-purpose" placeholder="例如：软件工程小组需求评审讨论"></label>
              </div>

              <div id="agent-fields-report_fault" class="agent-field-group" hidden>
                <div class="two-fields">
                  <label>报修座位编号（二选一）<input id="agent-fault-seat" placeholder="如 A02"></label>
                  <label>或整室编号（二选一）<input id="agent-fault-room" placeholder="如 LIB-1"></label>
                </div>
                <label>故障标题（至少 4 字）<input id="agent-fault-title" placeholder="例如：A02 桌下电源松动"></label>
                <label>故障描述（至少 10 字）<textarea id="agent-fault-desc" rows="2" placeholder="请详细描述故障现象与发生位置"></textarea></label>
                <label>紧急程度
                  <select id="agent-fault-severity">
                    <option value="normal">普通 (normal)</option>
                    <option value="low">较低 (low)</option>
                    <option value="high">较高 (high)</option>
                    <option value="urgent">紧急 (urgent)</option>
                  </select>
                </label>
              </div>

              <div id="agent-fields-cancel" class="agent-field-group" hidden>
                <label>要取消的业务单号<input id="agent-cancel-id" placeholder="输入 RSV-... / ROOM-... / WO-..."></label>
              </div>

              <button type="submit" class="primary-button full-width">第一步：生成待确认摘要（Preview）</button>
            </form>
            <p class="agent-footnote">说明：本抽屉用于核对两阶段确认单与验证公开 API 契约；完整自然语言模型对话由 <code>optional-agent/dsh-campus-resource/</code> 接入课程 DSH 运行时完成。</p>
          </div>
        </section>
      </div>
    `;

    document.body.append(backdrop, drawer);
    this.backdrop = backdrop;
    this.drawer = drawer;
    this.bindDrawerEvents();
  }

  bindDrawerEvents() {
    this.drawer.querySelector('#agent-close-btn').addEventListener('click', () => this.close());
    this.drawer.querySelector('#agent-refresh-btn').addEventListener('click', () => this.refreshAll());

    this.drawer.querySelectorAll('[data-agent-tab]').forEach((tabBtn) => {
      tabBtn.addEventListener('click', () => this.switchTab(tabBtn.dataset.agentTab));
    });

    this.drawer.querySelectorAll('[data-sample-prompt]').forEach((chip) => {
      chip.addEventListener('click', () => {
        const input = this.drawer.querySelector('#agent-ambiguity-input');
        input.value = chip.dataset.samplePrompt;
        this.runAmbiguityCheck();
      });
    });

    this.drawer.querySelector('#agent-ambiguity-check').addEventListener('click', () => this.runAmbiguityCheck());
    this.drawer.querySelector('#agent-action-type').addEventListener('change', () => this.syncActionFields());
    this.drawer.querySelector('#agent-preview-form').addEventListener('submit', (event) => this.submitPreview(event));

    this.drawer.addEventListener('click', async (event) => {
      const confirmBtn = event.target.closest('[data-agent-confirm]');
      const cancelBtn = event.target.closest('[data-agent-cancel]');
      if (confirmBtn) {
        await this.decideAction(confirmBtn.dataset.agentConfirm, true);
      } else if (cancelBtn) {
        await this.decideAction(cancelBtn.dataset.agentCancel, false);
      }
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && this.isOpen) this.close();
    });
  }

  bindObservers() {
    const headerUser = document.querySelector('#header-user');
    const userBadge = document.querySelector('#user-badge');
    if (!headerUser) return;

    const handleSessionChange = () => {
      const loggedIn = !headerUser.hidden;
      const signature = loggedIn ? (userBadge?.textContent || 'active') : '';
      if (!loggedIn) {
        this.activeUserSignature = '';
        this.close();
        this.updatePendingBadge(0);
        return;
      }
      if (signature !== this.activeUserSignature) {
        this.activeUserSignature = signature;
        this.refreshAll();
      }
    };

    const observer = new MutationObserver(handleSessionChange);
    observer.observe(headerUser, { attributes: true, attributeFilter: ['hidden'] });
    if (userBadge) {
      observer.observe(userBadge, { childList: true, characterData: true, subtree: true });
    }
    handleSessionChange();
  }

  switchTab(tabName) {
    this.activeTab = tabName;
    this.drawer.querySelectorAll('[data-agent-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.agentTab === tabName);
    });
    this.drawer.querySelector('#agent-panel-pending').hidden = tabName !== 'pending';
    this.drawer.querySelector('#agent-panel-sandbox').hidden = tabName !== 'sandbox';
  }

  showFeedback(message, tone = 'info') {
    const box = this.drawer.querySelector('#agent-feedback');
    if (!message) {
      box.hidden = true;
      box.textContent = '';
      return;
    }
    box.hidden = false;
    box.dataset.tone = tone;
    box.textContent = message;
  }

  updatePendingBadge(count) {
    if (!this.pendingBadge) return;
    this.pendingBadge.textContent = String(count);
    this.pendingBadge.hidden = count <= 0;
    const tabCount = this.drawer?.querySelector('#agent-tab-count');
    if (tabCount) tabCount.textContent = count > 0 ? `(${count})` : '';
  }

  open() {
    this.isOpen = true;
    this.backdrop.hidden = false;
    this.drawer.hidden = false;
    this.showFeedback('');
    this.refreshAll();
    window.clearInterval(this.pollTimer);
    this.pollTimer = window.setInterval(() => {
      if (this.isOpen) this.refreshActionsOnly();
    }, 20000);
  }

  close() {
    this.isOpen = false;
    if (this.backdrop) this.backdrop.hidden = true;
    if (this.drawer) this.drawer.hidden = true;
    window.clearInterval(this.pollTimer);
    this.pollTimer = null;
  }

  syncActionFields() {
    const type = this.drawer.querySelector('#agent-action-type').value;
    this.drawer.querySelector('#agent-fields-reserve_seat').hidden = type !== 'reserve_seat';
    this.drawer.querySelector('#agent-fields-submit_room_application').hidden = type !== 'submit_room_application';
    this.drawer.querySelector('#agent-fields-report_fault').hidden = type !== 'report_fault';
    this.drawer.querySelector('#agent-fields-cancel').hidden = !type.startsWith('cancel_');
  }

  runAmbiguityCheck() {
    const text = this.drawer.querySelector('#agent-ambiguity-input').value;
    const result = analyzeIntentAmbiguity(text);
    const box = this.drawer.querySelector('#agent-ambiguity-result');
    box.hidden = false;
    const blocked = result.missing.length > 0;
    box.className = `agent-clarify-box ${blocked ? 'blocked' : 'ready'}`;
    box.innerHTML = `
      <div class="agent-clarify-title">${blocked ? '已拦截：缺失必填字段，强制追问禁止猜测' : '参数完整：可进入两阶段 Preview 流程'}</div>
      <div class="agent-clarify-meta">识别意图：<strong>${escapeHtml(result.intent)}</strong></div>
      ${blocked ? `<ul>${result.missing.map((item) => `<li>缺失：${escapeHtml(item)}</li>`).join('')}</ul>` : ''}
      <p class="agent-clarify-question">Agent 应回复用户：${escapeHtml(result.question)}</p>
    `;
  }

  async refreshAll() {
    try {
      const [actions, capabilities, rooms] = await Promise.all([
        apiRequest('/api/v1/agent/actions?limit=30'),
        apiRequest('/api/v1/agent/capabilities'),
        apiRequest('/api/v1/rooms'),
      ]);
      this.actions = actions;
      this.capabilities = capabilities;
      this.rooms = rooms;
      this.renderActions();
      this.renderCapabilities();
      this.populateRoomSelect();
    } catch {
      // Ignore transient errors before login completes.
    }
  }

  async refreshActionsOnly() {
    try {
      this.actions = await apiRequest('/api/v1/agent/actions?limit=30');
      this.renderActions();
    } catch {
      // Keep last known view on polling error.
    }
  }

  populateRoomSelect() {
    const select = this.drawer.querySelector('#agent-room-id');
    const classrooms = this.rooms.filter((room) => room.room_type === 'classroom');
    const list = classrooms.length ? classrooms : this.rooms;
    select.innerHTML = list.map((room) => (
      `<option value="${escapeHtml(room.id)}">${escapeHtml(room.name)} (${escapeHtml(room.id)} · ${escapeHtml(room.open_time)}–${escapeHtml(room.close_time)})</option>`
    )).join('');
  }

  renderCapabilities() {
    const el = this.drawer.querySelector('#agent-rbac-summary');
    if (!this.capabilities) return;
    const allowed = this.capabilities.allowed_actions || [];
    if (!allowed.length) {
      el.textContent = '当前角色在服务端 RBAC 下没有可执行的 Agent 写操作权限（所有写操作均会被后端拒绝）。';
      return;
    }
    const names = allowed.map((code) => ACTION_LABELS[code] || code).join('、');
    el.textContent = `当前账号允许预览的写操作（${allowed.length} 项）：${names}。`;
  }

  renderActions() {
    const pending = this.actions.filter((item) => item.effective_status === 'pending');
    const history = this.actions.filter((item) => item.effective_status !== 'pending');
    this.updatePendingBadge(pending.length);

    const pendingContainer = this.drawer.querySelector('#agent-pending-list');
    pendingContainer.innerHTML = pending.length
      ? pending.map((item) => `
        <article class="agent-card pending">
          <div class="agent-card-top">
            <span class="agent-action-tag">${escapeHtml(item.action_label || ACTION_LABELS[item.action_type] || item.action_type)}</span>
            <span class="agent-ttl">有效至 ${escapeHtml(item.expires_at.replace('T', ' '))}</span>
          </div>
          <div class="agent-summary-text">${escapeHtml(item.summary)}</div>
          <div class="agent-card-meta">待确认单号：<code>${escapeHtml(item.id)}</code> · 尚未写入业务库</div>
          <details class="agent-payload-details">
            <summary>核对结构化参数</summary>
            <pre>${escapeHtml(JSON.stringify(item.payload, null, 2))}</pre>
          </details>
          <div class="agent-card-actions">
            <button type="button" class="primary-button" data-agent-confirm="${escapeHtml(item.id)}">确认执行</button>
            <button type="button" class="small-button danger" data-agent-cancel="${escapeHtml(item.id)}">拒绝并取消</button>
          </div>
        </article>
      `).join('')
      : '<div class="empty-state">当前没有待确认的 Agent 操作。在 DSH 会话或「意图追问与联调」页生成预览后将实时显示在这里。</div>';

    const historyContainer = this.drawer.querySelector('#agent-history-list');
    historyContainer.innerHTML = history.length
      ? history.slice(0, 12).map((item) => {
        const state = item.effective_status;
        const resultId = item.result?.id ? ` · 结果单号 ${item.result.id}` : '';
        return `
          <article class="agent-card ${escapeHtml(state)}">
            <div class="agent-card-top">
              <span class="agent-action-tag subtle">${escapeHtml(item.action_label || ACTION_LABELS[item.action_type] || item.action_type)}</span>
              <span class="record-status ${state === 'executed' ? '' : 'closed'}">${escapeHtml(STATUS_LABELS[state] || state)}</span>
            </div>
            <div class="agent-summary-text">${escapeHtml(item.summary)}</div>
            <div class="agent-card-meta"><code>${escapeHtml(item.id)}</code> · ${escapeHtml(item.created_at.replace('T', ' '))}${escapeHtml(resultId)}</div>
          </article>
        `;
      }).join('')
      : '<div class="empty-state">暂无历史确认记录。</div>';
  }

  buildPreviewPayload(actionType) {
    if (actionType === 'reserve_seat') {
      const date = this.drawer.querySelector('#agent-seat-date').value;
      const hour = (this.drawer.querySelector('#agent-seat-hour').value || '').slice(0, 5);
      return {
        seat_id: this.drawer.querySelector('#agent-seat-id').value.trim(),
        start_at: date && hour ? `${date}T${hour}` : '',
        duration_hours: Number(this.drawer.querySelector('#agent-seat-hours').value),
      };
    }
    if (actionType === 'submit_room_application') {
      return {
        room_id: this.drawer.querySelector('#agent-room-id').value,
        start_at: this.drawer.querySelector('#agent-room-start').value,
        end_at: this.drawer.querySelector('#agent-room-end').value,
        purpose: this.drawer.querySelector('#agent-room-purpose').value.trim(),
      };
    }
    if (actionType === 'report_fault') {
      const seatId = this.drawer.querySelector('#agent-fault-seat').value.trim();
      const roomId = this.drawer.querySelector('#agent-fault-room').value.trim();
      return {
        seat_id: seatId || null,
        room_id: roomId || null,
        title: this.drawer.querySelector('#agent-fault-title').value.trim(),
        description: this.drawer.querySelector('#agent-fault-desc').value.trim(),
        severity: this.drawer.querySelector('#agent-fault-severity').value,
      };
    }
    const idValue = this.drawer.querySelector('#agent-cancel-id').value.trim();
    if (actionType === 'cancel_reservation') return { reservation_id: idValue };
    if (actionType === 'cancel_classroom_application') return { application_id: idValue };
    return { work_order_id: idValue };
  }

  async submitPreview(event) {
    event.preventDefault();
    const actionType = this.drawer.querySelector('#agent-action-type').value;
    const payload = this.buildPreviewPayload(actionType);
    this.showFeedback('');
    try {
      const created = await apiRequest('/api/v1/agent/actions/preview', {
        method: 'POST',
        body: JSON.stringify({ action_type: actionType, payload }),
      });
      await this.refreshActionsOnly();
      this.switchTab('pending');
      this.showFeedback(`已生成待确认摘要单 ${created.id}（尚未写库），请核对无误后点击「确认执行」。`, 'success');
    } catch (error) {
      this.showFeedback(error.message, 'error');
    }
  }

  async decideAction(actionId, confirmed) {
    this.showFeedback('');
    try {
      const result = await apiRequest(`/api/v1/agent/actions/${encodeURIComponent(actionId)}/confirm`, {
        method: 'POST',
        body: JSON.stringify({ confirmed }),
      });
      await this.refreshActionsOnly();
      if (confirmed) {
        const businessId = result.result?.id ? `（业务单号 ${result.result.id}）` : '';
        this.showFeedback(`操作 ${actionId} 已确认并执行成功${businessId}。`, 'success');
        // Refresh main workspace lists if mounted in the host shell.
        ['#refresh-reservations', '#refresh-classrooms', '#refresh-work-orders', '#refresh-notifications']
          .forEach((selector) => document.querySelector(selector)?.click());
      } else {
        this.showFeedback(`操作 ${actionId} 已拒绝取消，未对业务数据做任何修改。`, 'info');
      }
    } catch (error) {
      this.showFeedback(error.message, 'error');
      await this.refreshActionsOnly();
    }
  }
}

if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => new AgentAssistantController(), { once: true });
  } else {
    new AgentAssistantController();
  }
}
