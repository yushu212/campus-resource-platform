import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  ACTION_TYPES,
  createToolDefinitions,
  getEndpoint,
  validatePreviewPayload,
  validateSeatSearchArgs,
} from './tools.js';

const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url));

test('registers complete public-API toolset including campus_list_rooms', () => {
  const tools = createToolDefinitions(async () => {
    throw new Error('network should not be called in schema registration test');
  });
  const names = tools.map((tool) => tool.name);
  assert.deepEqual(names, [
    'campus_list_rooms',
    'campus_get_capabilities',
    'campus_search_seats',
    'campus_my_reservations',
    'campus_my_classroom_applications',
    'campus_my_work_orders',
    'campus_my_notifications',
    'campus_list_pending_actions',
    'campus_preview_write',
    'campus_confirm_write',
  ]);

  const seatTool = tools.find((tool) => tool.name === 'campus_search_seats');
  assert.equal(seatTool.parameters.date.required, true);
  assert.equal(seatTool.parameters.start_time.required, true);
  assert.equal(seatTool.parameters.duration_hours.required, true);
  assert.match(seatTool.description, /反问/);

  const previewTool = tools.find((tool) => tool.name === 'campus_preview_write');
  assert.match(previewTool.description, /严禁猜测/);
  assert.match(previewTool.description, /campus_confirm_write/);
});

test('endpoint validation enforces HTTPS outside loopback and rejects embedded credentials', () => {
  assert.equal(
    getEndpoint({ CAMPUS_API_BASE_URL: 'http://127.0.0.1:8000/' }),
    'http://127.0.0.1:8000',
  );
  assert.equal(
    getEndpoint({ CAMPUS_API_BASE_URL: 'https://campus.example.edu/base/' }),
    'https://campus.example.edu/base',
  );
  assert.throws(() => getEndpoint({ CAMPUS_API_BASE_URL: 'http://campus.example.edu' }));
  assert.throws(() => getEndpoint({ CAMPUS_API_BASE_URL: 'https://user:pass@campus.example.edu' }));
  assert.throws(() => getEndpoint({ CAMPUS_API_BASE_URL: 'https://campus.example.edu?x=1' }));
  assert.throws(() => getEndpoint({}));
});

test('missing-parameter guardrail blocks hallucinated guesses before any HTTP call', async () => {
  let called = 0;
  const tools = Object.fromEntries(
    createToolDefinitions(async () => {
      called += 1;
      return {};
    }).map((tool) => [tool.name, tool]),
  );

  // Ambiguous seat search without date or non-whole-hour time
  const badSearch = await tools.campus_search_seats.execute({ date: '2026-12-25', start_time: '10:30', duration_hours: 2 });
  assert.equal(badSearch.needs_clarification, true);
  assert.equal(badSearch.executed, false);
  assert.ok(badSearch.missing_fields.some((item) => item.includes('start_time')));

  // Ambiguous "帮我约间教室" without room_id, times, or purpose
  const badRoom = await tools.campus_preview_write.execute({
    action_type: 'submit_room_application',
    payload: { room_id: 'C201' },
  });
  assert.equal(badRoom.needs_clarification, true);
  assert.equal(badRoom.executed, false);
  assert.ok(badRoom.missing_fields.some((item) => item.includes('start_at')));
  assert.ok(badRoom.missing_fields.some((item) => item.includes('purpose')));

  // Ambiguous fault report specifying both seat_id and room_id
  const badFault = await tools.campus_preview_write.execute({
    action_type: 'report_fault',
    payload: {
      seat_id: 'A01',
      room_id: 'LIB-1',
      title: 'Socket issue',
      description: 'Power socket cannot charge laptops.',
    },
  });
  assert.equal(badFault.needs_clarification, true);

  // Invalid confirm arguments
  const badConfirm = await tools.campus_confirm_write.execute({ action_id: 'ACT-1', confirmed: 'yes' });
  assert.equal(badConfirm.needs_clarification, true);

  assert.equal(called, 0, 'guardrails must return clarification before issuing HTTP requests');
});

test('campus_list_rooms and two-stage preview/confirm issue expected public HTTP calls', async () => {
  const requests = [];
  const tools = Object.fromEntries(
    createToolDefinitions(async (path, _exec, options = {}) => {
      requests.push({ path, method: options.method || 'GET', body: options.body });
      if (path.startsWith('/api/v1/rooms')) return [{ id: 'C201', name: 'Classroom 201', room_type: 'classroom' }];
      if (path === '/api/v1/agent/actions/preview') return { id: 'ACT-TEST', status: 'pending', summary: 'preview' };
      if (path === '/api/v1/agent/actions/ACT-TEST/confirm') {
        return { id: 'ACT-TEST', status: options.body.confirmed ? 'executed' : 'cancelled' };
      }
      return {};
    }).map((tool) => [tool.name, tool]),
  );

  const roomResult = await tools.campus_list_rooms.execute({ room_type: 'classroom' });
  assert.equal(roomResult.count, 1);
  assert.equal(requests[0].path, '/api/v1/rooms?room_type=classroom');

  const previewResult = await tools.campus_preview_write.execute({
    action_type: 'reserve_seat',
    payload: { seat_id: 'A01', start_at: '2026-12-25T10:00', duration_hours: 2 },
  });
  assert.equal(previewResult.id, 'ACT-TEST');
  assert.equal(requests[1].method, 'POST');
  assert.equal(requests[1].path, '/api/v1/agent/actions/preview');

  const cancelResult = await tools.campus_confirm_write.execute({
    action_id: 'ACT-TEST',
    confirmed: false,
  });
  assert.equal(cancelResult.executed, false);
  assert.equal(cancelResult.status, 'cancelled');
  assert.deepEqual(requests[2].body, { confirmed: false });
});

test('bundle manifest, cordis patch, and static API-only isolation stay consistent', () => {
  const pkg = JSON.parse(readFileSync(join(PLUGIN_DIR, 'package.json'), 'utf8'));
  const patchYml = readFileSync(join(PLUGIN_DIR, 'cordis.patch.yml'), 'utf8');
  const indexSource = readFileSync(join(PLUGIN_DIR, 'index.js'), 'utf8');
  const toolsSource = readFileSync(join(PLUGIN_DIR, 'tools.js'), 'utf8');

  assert.equal(pkg.name, 'campus-resource-dsh-plugin');
  assert.equal(pkg.dsh?.bundle?.patch, './cordis.patch.yml');
  assert.ok(pkg.files.includes('tools.js'));
  assert.match(patchYml, /name:\s*campus-resource-dsh-plugin/);
  assert.match(indexSource, /@deepseek-ai\/dsh-tools/);
  assert.equal(ACTION_TYPES.size, 6);
  assert.equal(validateSeatSearchArgs({ date: '2026-12-25', start_time: '10:00', duration_hours: 2 }), null);
  assert.equal(
    validatePreviewPayload('cancel_reservation', { reservation_id: 'RSV-123' }),
    null,
  );
  for (const forbidden of ['sqlite3', 'sqlalchemy', 'campus_app', '/internal/v1/']) {
    assert.ok(!toolsSource.includes(forbidden), `tools.js must not reference ${forbidden}`);
    assert.ok(!indexSource.includes(forbidden), `index.js must not reference ${forbidden}`);
  }
});
