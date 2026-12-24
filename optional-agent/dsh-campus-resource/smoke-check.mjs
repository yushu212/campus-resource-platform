/**
 * End-to-end HTTP contract smoke check for the optional DSH plugin.
 *
 * Exercises the real running Campus Resource Platform over HTTP using a
 * freshly minted student personal API token (no DB access, no admin token):
 *   1. campus_list_rooms & campus_get_capabilities
 *   2. campus_search_seats (guardrail check + real query)
 *   3. campus_preview_write (incomplete payload rejected without DB write)
 *   4. campus_preview_write -> verify no reservation yet -> cancel via confirmed=false
 *   5. campus_preview_write -> confirm via confirmed=true -> verify in campus_my_reservations
 *   6. cancel the smoke reservation via two-stage preview -> confirm
 *   7. revoke personal API token and confirm subsequent API call returns HTTP 401
 */

import assert from 'node:assert/strict';
import { createToolDefinitions } from './tools.js';

const BASE_URL = (process.env.SMOKE_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const DEMO_USERNAME = process.env.SMOKE_USERNAME || 'student';
const DEMO_PASSWORD = process.env.DEMO_PASSWORD || 'demo2026';

function tomorrowShanghaiDate() {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date(Date.now() + 24 * 60 * 60 * 1000));
  const map = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${map.year}-${map.month}-${map.day}`;
}

async function waitForHealth() {
  for (let attempt = 0; attempt < 30; attempt += 1) {
    try {
      const response = await fetch(`${BASE_URL}/health`);
      if (response.ok) return;
    } catch {
      // Retry until service is ready.
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error(`Campus API at ${BASE_URL} did not become healthy`);
}

async function main() {
  await waitForHealth();

  // Login as student to mint a short-lived personal token for this smoke run.
  const loginResp = await fetch(`${BASE_URL}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: DEMO_USERNAME, password: DEMO_PASSWORD }),
  });
  assert.equal(loginResp.status, 200, `student login failed: HTTP ${loginResp.status}`);
  const rawCookie = loginResp.headers.get('set-cookie') || '';
  const sessionCookie = rawCookie.split(';')[0];
  assert.ok(sessionCookie.startsWith('campus_session='), 'missing session cookie from login');

  const tokenResp = await fetch(`${BASE_URL}/api/v1/auth/tokens`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Cookie: sessionCookie },
    body: JSON.stringify({ label: 'CI DSH Contract Smoke' }),
  });
  assert.equal(tokenResp.status, 201, `personal token creation failed: HTTP ${tokenResp.status}`);
  const { token } = await tokenResp.json();

  const tokenListResp = await fetch(`${BASE_URL}/api/v1/auth/tokens`, {
    headers: { Cookie: sessionCookie },
  });
  const tokenRows = await tokenListResp.json();
  const createdTokenRow = tokenRows.find((item) => item.label === 'CI DSH Contract Smoke');
  assert.ok(createdTokenRow, 'created personal token should appear in token list');

  process.env.CAMPUS_API_BASE_URL = BASE_URL;
  process.env.CAMPUS_API_TOKEN = token;

  const tools = Object.fromEntries(createToolDefinitions().map((tool) => [tool.name, tool]));
  const date = tomorrowShanghaiDate();
  let createdReservationId = null;

  try {
    // 1. Discover rooms & gateway capabilities via public API.
    const rooms = await tools.campus_list_rooms.execute({});
    assert.ok(rooms.count > 0, 'campus_list_rooms should return at least one room');

    const caps = await tools.campus_get_capabilities.execute({});
    assert.equal(caps.capabilities.confirmation_policy.direct_write_allowed, false);
    assert.ok(caps.capabilities.allowed_actions.includes('reserve_seat'));

    // 2. Verify missing-parameter clarification guardrail before querying.
    const clarifiedSearch = await tools.campus_search_seats.execute({ date });
    assert.equal(clarifiedSearch.needs_clarification, true);

    // Query an open 16:00 slot (distinct from scripts/smoke_check.py 10:00 and 15:00 slots).
    const seatSearch = await tools.campus_search_seats.execute({
      date,
      start_time: '16:00',
      duration_hours: 1,
    });
    const availableSeat = seatSearch.seats.find((seat) => seat.available);
    assert.ok(availableSeat, `no available seat found on ${date} at 16:00`);

    // 3. Verify incomplete write preview triggers clarification guardrail without touching DB.
    const clarifiedWrite = await tools.campus_preview_write.execute({
      action_type: 'submit_room_application',
      payload: { room_id: 'C201' },
    });
    assert.equal(clarifiedWrite.needs_clarification, true);
    assert.equal(clarifiedWrite.executed, false);

    // 4. Preview -> verify no reservation written -> reject with confirmed=false.
    const beforeReservations = (await tools.campus_my_reservations.execute({})).reservations;
    const rejectedPreview = await tools.campus_preview_write.execute({
      action_type: 'reserve_seat',
      payload: {
        seat_id: availableSeat.id,
        start_at: `${date}T16:00`,
        duration_hours: 1,
      },
    });
    assert.equal(rejectedPreview.status, 'pending');
    assert.equal(rejectedPreview.confirmation_required, true);

    const pendingList = await tools.campus_list_pending_actions.execute({ status: 'pending' });
    assert.ok(pendingList.actions.some((item) => item.id === rejectedPreview.id));

    const cancelled = await tools.campus_confirm_write.execute({
      action_id: rejectedPreview.id,
      confirmed: false,
    });
    assert.equal(cancelled.status, 'cancelled');
    assert.equal(cancelled.executed, false);

    const afterRejectReservations = (await tools.campus_my_reservations.execute({})).reservations;
    assert.equal(
      afterRejectReservations.length,
      beforeReservations.length,
      'rejected preview must not create any reservation',
    );

    // 5. Preview -> confirm with confirmed=true -> verify reservation persisted.
    const bookingPreview = await tools.campus_preview_write.execute({
      action_type: 'reserve_seat',
      payload: {
        seat_id: availableSeat.id,
        start_at: `${date}T16:00`,
        duration_hours: 1,
      },
    });
    const bookingConfirmed = await tools.campus_confirm_write.execute({
      action_id: bookingPreview.id,
      confirmed: true,
    });
    assert.equal(bookingConfirmed.status, 'executed');
    assert.equal(bookingConfirmed.executed, true);
    createdReservationId = bookingConfirmed.result.id;

    const afterConfirmReservations = (await tools.campus_my_reservations.execute({})).reservations;
    assert.ok(
      afterConfirmReservations.some((item) => item.id === createdReservationId && item.status === 'confirmed'),
      'confirmed reservation should appear in campus_my_reservations',
    );

    // 6. Clean up the smoke reservation through the same two-stage preview -> confirm contract.
    const cancelPreview = await tools.campus_preview_write.execute({
      action_type: 'cancel_reservation',
      payload: { reservation_id: createdReservationId },
    });
    const cancelConfirmed = await tools.campus_confirm_write.execute({
      action_id: cancelPreview.id,
      confirmed: true,
    });
    assert.equal(cancelConfirmed.status, 'executed');
    assert.equal(cancelConfirmed.result.status, 'cancelled');
    createdReservationId = null;

    console.log(
      `DSH plugin HTTP contract smoke passed: rooms=${rooms.count}, seat=${availableSeat.id}, preview/reject/confirm/cancel verified`,
    );
  } finally {
    // Always revoke the temporary personal token and verify revocation works.
    await fetch(`${BASE_URL}/api/v1/auth/tokens/${createdTokenRow.id}`, {
      method: 'DELETE',
      headers: { Cookie: sessionCookie },
    });
    let revokedRejected = false;
    try {
      await tools.campus_list_rooms.execute({});
    } catch (error) {
      revokedRejected = String(error.message).includes('HTTP 401');
    }
    assert.equal(revokedRejected, true, 'revoked personal token must be rejected with HTTP 401');
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
