/**
 * Public-API-only tool definitions and anti-hallucination guardrails for the
 * optional DSH Campus Resource Agent plugin (Member F).
 *
 * Security & architecture invariants:
 * - Zero database access and zero Python backend imports.
 * - Communicates exclusively over HTTP/HTTPS with /api/v1/* endpoints using a
 *   user-scoped Bearer token from CAMPUS_API_TOKEN.
 * - Never guesses missing dates, whole-hour times, rooms, seats, or purposes;
 *   returns structured clarification prompts instead.
 * - All write operations strictly require a two-stage preview -> explicit
 *   human confirmation -> confirm flow.
 */

export const ACTION_TYPES = new Set([
  'reserve_seat',
  'submit_room_application',
  'report_fault',
  'cancel_reservation',
  'cancel_classroom_application',
  'cancel_work_order',
]);

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const WHOLE_HOUR_RE = /^([01]\d|2[0-3]):00$/;
const ISO_WHOLE_HOUR_RE = /^\d{4}-\d{2}-\d{2}T([01]\d|2[0-3]):00(:00)?$/;

function isMissing(value) {
  return value === undefined || value === null || (typeof value === 'string' && !value.trim());
}

function clarification(missingFields, promptToUser, extra = {}) {
  return {
    needs_clarification: true,
    executed: false,
    missing_fields: missingFields,
    prompt_to_user: promptToUser,
    guardrail: 'missing_required_parameters',
    ...extra,
  };
}

export function getEndpoint(env = process.env) {
  const raw = env.CAMPUS_API_BASE_URL;
  if (!raw) throw new Error('未设置 CAMPUS_API_BASE_URL');
  const url = new URL(raw);
  const local = ['localhost', '127.0.0.1', '::1'].includes(url.hostname);
  if (url.protocol !== 'https:' && !(local && url.protocol === 'http:')) {
    throw new Error('校园平台 API 必须使用 HTTPS；本机回环地址可用 HTTP');
  }
  if (url.username || url.password || url.search || url.hash) {
    throw new Error('CAMPUS_API_BASE_URL 不能包含账号、密码、查询参数或片段');
  }
  return url.toString().replace(/\/$/, '');
}

export async function apiRequest(path, exec = {}, { method = 'GET', body, env = process.env } = {}) {
  if (typeof path !== 'string' || !path.startsWith('/api/v1/')) {
    throw new Error('DSH 插件只允许调用公开 /api/v1/ 接口，禁止访问内部接口');
  }
  const token = env.CAMPUS_API_TOKEN;
  if (!token) throw new Error('未设置 CAMPUS_API_TOKEN');
  const response = await fetch(new URL(path, `${getEndpoint(env)}/`), {
    method,
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${token}`,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    signal: exec?.signal,
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload?.detail;
    const message = typeof detail === 'string'
      ? detail
      : (detail?.message || (detail ? JSON.stringify(detail) : ''));
    throw new Error(`校园平台返回 HTTP ${response.status}${message ? `：${message}` : ''}`);
  }
  return payload;
}

export function validateSeatSearchArgs(args = {}) {
  const missing = [];
  if (isMissing(args.date) || !DATE_RE.test(String(args.date))) {
    missing.push('date (YYYY-MM-DD)');
  }
  if (isMissing(args.start_time) || !WHOLE_HOUR_RE.test(String(args.start_time))) {
    missing.push('start_time (整点 HH:00)');
  }
  const duration = Number(args.duration_hours);
  if (!Number.isInteger(duration) || duration < 1 || duration > 24) {
    missing.push('duration_hours (正整数小时)');
  }
  if (missing.length > 0) {
    return clarification(
      missing,
      `查询座位前需要用户明确提供：${missing.join('、')}。请先向用户追问澄清，不要自行猜测日期、整点时间或时长。`,
    );
  }
  return null;
}

export function validatePreviewPayload(actionType, payload) {
  if (!ACTION_TYPES.has(actionType)) {
    return clarification(
      ['action_type'],
      `不支持的业务操作类型：${String(actionType)}。请确认用户意图后再发起预览。`,
    );
  }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    return clarification(['payload'], '缺少操作参数对象，请先向用户追问具体信息。');
  }

  const missing = [];
  if (actionType === 'reserve_seat') {
    if (isMissing(payload.seat_id)) missing.push('seat_id (座位编号)');
    if (isMissing(payload.start_at) || !ISO_WHOLE_HOUR_RE.test(String(payload.start_at))) {
      missing.push('start_at (整点开始时间 YYYY-MM-DDTHH:00)');
    }
    const hours = Number(payload.duration_hours);
    if (!Number.isInteger(hours) || hours < 1 || hours > 24) {
      missing.push('duration_hours (整数小时)');
    }
  } else if (actionType === 'submit_room_application') {
    if (isMissing(payload.room_id)) missing.push('room_id (教室编号)');
    if (isMissing(payload.start_at) || !ISO_WHOLE_HOUR_RE.test(String(payload.start_at))) {
      missing.push('start_at (整点开始时间 YYYY-MM-DDTHH:00)');
    }
    if (isMissing(payload.end_at) || !ISO_WHOLE_HOUR_RE.test(String(payload.end_at))) {
      missing.push('end_at (整点结束时间 YYYY-MM-DDTHH:00)');
    }
    if (isMissing(payload.purpose) || String(payload.purpose).trim().length < 5) {
      missing.push('purpose (至少 5 个字的申请用途)');
    }
  } else if (actionType === 'report_fault') {
    const hasSeat = !isMissing(payload.seat_id);
    const hasRoom = !isMissing(payload.room_id);
    if (hasSeat === hasRoom) {
      missing.push('seat_id 或 room_id (二选一，明确报修目标)');
    }
    if (isMissing(payload.title) || String(payload.title).trim().length < 4) {
      missing.push('title (至少 4 个字的故障标题)');
    }
    if (isMissing(payload.description) || String(payload.description).trim().length < 10) {
      missing.push('description (至少 10 个字的故障描述)');
    }
  } else if (actionType === 'cancel_reservation') {
    if (isMissing(payload.reservation_id)) missing.push('reservation_id (预约单号)');
  } else if (actionType === 'cancel_classroom_application') {
    if (isMissing(payload.application_id)) missing.push('application_id (教室申请单号)');
  } else if (actionType === 'cancel_work_order') {
    if (isMissing(payload.work_order_id)) missing.push('work_order_id (报修工单号)');
  }

  if (missing.length > 0) {
    return clarification(
      missing,
      `生成待确认摘要前缺少必填信息：${missing.join('、')}。请立即向用户反问补齐，严禁自行脑补默认日期、时段、空间或用途。`,
      { action_type: actionType },
    );
  }
  return null;
}

export function createToolDefinitions(requestImpl = apiRequest) {
  return [
    {
      name: 'campus_list_rooms',
      description: '查询当前账号有权访问的开放空间/房间目录（含编号、名称、区域、类型 study/classroom、容量与开放时间）。当用户未指定具体教室或自习室编号时，应先调用此工具获取真实空间列表供用户选择，禁止猜测房间编号。只查询，不会写入。',
      parameters: {
        room_type: {
          type: 'string',
          description: '可选：按类型筛选，仅支持 study（自习室）或 classroom（教室）',
        },
      },
      async execute(args = {}, exec = {}) {
        const query = new URLSearchParams();
        if (args.room_type !== undefined && args.room_type !== '') {
          if (!['study', 'classroom'].includes(args.room_type)) {
            return clarification(
              ['room_type'],
              'room_type 只能是 study 或 classroom，或省略以查看全部空间。',
            );
          }
          query.set('room_type', args.room_type);
        }
        const suffix = query.toString() ? `?${query}` : '';
        const rooms = await requestImpl(`/api/v1/rooms${suffix}`, exec);
        return { count: rooms.length, rooms };
      },
    },
    {
      name: 'campus_get_capabilities',
      description: '查询当前系统的公开预约规则（单次最长预约小时数）以及当前账号在 Agent 网关中允许执行的写操作契约与必填字段。只查询，不会写入。',
      parameters: {},
      async execute(_args = {}, exec = {}) {
        const [settings, capabilities] = await Promise.all([
          requestImpl('/api/v1/public-settings', exec),
          requestImpl('/api/v1/agent/capabilities', exec),
        ]);
        return { public_settings: settings, capabilities };
      },
    },
    {
      name: 'campus_search_seats',
      description: '查询指定日期、整点开始时间和时长的座位可用状态、电源/无障碍属性及 M1/M2/M3 占用来源。日期、整点时间、时长缺一不可；如果用户没有说清，必须先反问澄清，严禁自行猜测默认日期或时间。只查询，不会预约。',
      parameters: {
        date: { type: 'string', required: true, description: '必填：学校本地日期，YYYY-MM-DD；缺失必先反问禁止猜测' },
        start_time: { type: 'string', required: true, description: '必填：整点开始时间，HH:00；缺失必先反问禁止猜测' },
        duration_hours: { type: 'number', required: true, description: '必填：1 到系统上限的整数小时；缺失必先反问禁止猜测' },
        area: { type: 'string', description: '可选：区域名称，可省略' },
        has_power: { type: 'boolean', description: '可选：只看有电源的座位' },
        accessible: { type: 'boolean', description: '可选：只看无障碍座位' },
      },
      async execute(args = {}, exec = {}) {
        const guard = validateSeatSearchArgs(args);
        if (guard) return guard;
        const query = new URLSearchParams({
          date: String(args.date),
          start_time: String(args.start_time),
          duration_hours: String(args.duration_hours),
        });
        for (const key of ['area', 'has_power', 'accessible']) {
          if (args[key] !== undefined) query.set(key, String(args[key]));
        }
        return requestImpl(`/api/v1/seats?${query}`, exec);
      },
    },
    {
      name: 'campus_my_reservations',
      description: '查看当前登录账号有权查看的座位预约记录。不要查询他人信息。只查询，不会修改。',
      parameters: {
        status: { type: 'string', description: '可选：按状态筛选（confirmed/checked_in/cancelled/expired）' },
      },
      async execute(args = {}, exec = {}) {
        const suffix = args.status ? `?status=${encodeURIComponent(args.status)}` : '';
        return { reservations: await requestImpl(`/api/v1/reservations${suffix}`, exec) };
      },
    },
    {
      name: 'campus_my_classroom_applications',
      description: '查看当前登录账号有权查看的整教室申请及两级审批状态。只查询，不会修改。',
      parameters: {
        status: { type: 'string', description: '可选：按状态筛选（pending/approved/rejected/cancelled/expired）' },
      },
      async execute(args = {}, exec = {}) {
        const suffix = args.status ? `?status=${encodeURIComponent(args.status)}` : '';
        return { applications: await requestImpl(`/api/v1/classroom-applications${suffix}`, exec) };
      },
    },
    {
      name: 'campus_my_work_orders',
      description: '查看当前登录账号有权查看的物业报修工单及处理状态。只查询，不会修改。',
      parameters: {},
      async execute(_args = {}, exec = {}) {
        return { work_orders: await requestImpl('/api/v1/work-orders', exec) };
      },
    },
    {
      name: 'campus_my_notifications',
      description: '查看当前登录账号的站内提醒和通知（预约提醒、审批进展、维修动态等）。只查询，不会修改。',
      parameters: {},
      async execute(_args = {}, exec = {}) {
        return { notifications: await requestImpl('/api/v1/notifications', exec) };
      },
    },
    {
      name: 'campus_list_pending_actions',
      description: '查看当前登录账号通过 Agent 发起的待确认或历史操作摘要单（含是否过期）。只查询，不会执行写入。',
      parameters: {
        status: { type: 'string', description: '可选：pending、executed、cancelled 或 expired' },
      },
      async execute(args = {}, exec = {}) {
        const query = new URLSearchParams();
        if (args.status) query.set('status', String(args.status));
        const suffix = query.toString() ? `?${query}` : '';
        const actions = await requestImpl(`/api/v1/agent/actions${suffix}`, exec);
        return { count: actions.length, actions };
      },
    },
    {
      name: 'campus_preview_write',
      description: '【写操作第一阶段】为预约座位、提交教室申请、报修或取消本人单据生成 5 分钟有效的待确认摘要单（不会落库修改业务数据）。日期、整点、空间、用途等必填参数缺失时必须先向用户反问澄清，严禁猜测默认值！生成摘要后必须把 summary 与单号原样展示给用户，等待用户明确同意后，才可调用 campus_confirm_write。',
      parameters: {
        action_type: {
          type: 'string',
          required: true,
          description: '必填：reserve_seat、submit_room_application、report_fault、cancel_reservation、cancel_classroom_application 或 cancel_work_order',
        },
        payload: {
          type: 'object',
          required: true,
          description: '必填：对应业务的完整参数对象；缺失任一必填项必先反问禁止猜测',
          additionalProperties: true,
        },
      },
      async execute(args = {}, exec = {}) {
        const guard = validatePreviewPayload(args.action_type, args.payload);
        if (guard) return guard;
        return requestImpl('/api/v1/agent/actions/preview', exec, {
          method: 'POST',
          body: { action_type: args.action_type, payload: args.payload },
        });
      },
    },
    {
      name: 'campus_confirm_write',
      description: '【写操作第二阶段】对一个已预览的待确认操作执行确认或取消。仅当用户在看到完整摘要后明确表示同意这一个操作时，才允许传 confirmed=true；若用户拒绝或改口，应传 confirmed=false 将待确认单标记为已取消。用户未明确表态时禁止调用。',
      parameters: {
        action_id: { type: 'string', required: true, description: '必填：campus_preview_write 返回的待确认操作编号（如 ACT-...）' },
        confirmed: { type: 'boolean', required: true, description: '必填：用户明确同意该摘要时传 true；用户明确拒绝时传 false 以取消预览' },
      },
      async execute(args = {}, exec = {}) {
        if (isMissing(args.action_id) || typeof args.confirmed !== 'boolean') {
          return clarification(
            ['action_id', 'confirmed'],
            '确认或取消待处理操作时必须提供 action_id 以及布尔值 confirmed，请向用户明确核对。',
          );
        }
        const response = await requestImpl(
          `/api/v1/agent/actions/${encodeURIComponent(String(args.action_id))}/confirm`,
          exec,
          {
            method: 'POST',
            body: { confirmed: args.confirmed },
          },
        );
        if (!args.confirmed) {
          return { ...response, executed: false };
        }
        return { ...response, executed: true };
      },
    },
  ];
}
