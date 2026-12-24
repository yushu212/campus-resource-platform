"""Mutation verification script to detect hollow AI tests (Difficulty #5).

Injects controlled, reversible business-logic faults one at a time and asserts that the
corresponding pytest suite FAILS (mutant killed). If any mutant survives (tests still pass),
this script exits non-zero so CI or reviewers reject weak tests.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Mutant:
    mutant_id: str
    owner: str
    description: str
    rel_path: str
    original: str
    mutated: str
    test_target: str


MUTANTS: list[Mutant] = [
    Mutant(
        mutant_id="M1-CONFLICT-GUARD",
        owner="M1 / 公共核心",
        description="绕过座位预约时段冲突拦截（预期预约冲突测试必败）",
        rel_path="backend/campus_app/modules/m1_seat/service.py",
        original='    if conflict:\n        raise HTTPException(409, {"message": conflict["reason"], "source": conflict})',
        mutated="    if False and conflict:\n        raise HTTPException(409, {'message': 'bypassed'})",
        test_target="backend/tests/test_regressions.py::test_overlapping_concurrent_requests_share_one_seat",
    ),
    Mutant(
        mutant_id="D-RBAC-AUDIT",
        owner="成员 E / D 公共层",
        description="注释掉 /admin/audit 的管理员权限校验（预期越权 403 测试必败）",
        rel_path="backend/campus_app/routers/shared.py",
        original='    if not has_permission(db, user, "audit:read"):\n        raise HTTPException(403, "只有管理员可以查看操作审计")',
        mutated='    if False and not has_permission(db, user, "audit:read"):\n        raise HTTPException(403, "只有管理员可以查看操作审计")',
        test_target="backend/tests/test_d_worker_mail_migrations.py::test_admin_audit_multi_dimensional_filters_and_rbac",
    ),
    Mutant(
        mutant_id="D-WORKER-NOSHOW",
        owner="成员 E / Worker",
        description="取消 15 分钟未签到自动释放时的违约标记（预期 Worker 行为测试必败）",
        rel_path="backend/campus_app/modules/m1_seat/service.py",
        original='    row.status = "expired"\n    row.violation = True',
        mutated='    row.status = "expired"\n    row.violation = False',
        test_target="backend/tests/test_d_worker_mail_migrations.py::test_worker_three_stage_reminders_idempotency_and_smtp_delivery",
    ),
    Mutant(
        mutant_id="D-EMAIL-PRIVACY",
        owner="成员 E / 邮件投递",
        description="破坏邮件去重状态更新（发送成功后不记录 email_sent_at，预期幂等测试必败）",
        rel_path="backend/campus_app/worker.py",
        original='                notification.email_sent_at = current\n                notification.email_last_error = ""',
        mutated='                notification.email_sent_at = None\n                notification.email_last_error = ""',
        test_target="backend/tests/test_d_worker_mail_migrations.py::test_worker_three_stage_reminders_idempotency_and_smtp_delivery",
    ),
]


def run_pytest(python_exe: str, root: Path, *targets: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{root / 'scratch.db'}", SMTP_HOST="")
    env.pop("TEST_POSTGRES_URL", None)
    env.pop("PYTHONPATH", None)
    return subprocess.run(
        [python_exe, "-B", "-m", "pytest", "-q", "--tb=short", *targets],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run reversible mutation verification.")
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python executable with pytest installed (default: current interpreter).",
    )
    parser.add_argument(
        "--report",
        default="",
        help="Optional Markdown file path to write the mutation verification table.",
    )
    args = parser.parse_args()

    results: list[tuple[Mutant, str]] = []
    survived = 0

    # Work on a disposable copy so an interrupt cannot alter the checkout.
    with tempfile.TemporaryDirectory(prefix="campus-mutations-") as tmp:
        root = Path(tmp)
        shutil.copytree(REPO_ROOT / "demo", root / "demo")
        shutil.copy2(REPO_ROOT / "pyproject.toml", root)
        shutil.copytree(
            REPO_ROOT / "backend",
            root / "backend",
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
        )
        targets = sorted({m.test_target for m in MUTANTS})
        baseline = run_pytest(args.python, root, *targets)
        if baseline.returncode:
            print(baseline.stdout, baseline.stderr, file=sys.stderr)
            return 2

        for mutant in MUTANTS:
            target_file = root / mutant.rel_path
            source = target_file.read_text(encoding="utf-8")
            if source.count(mutant.original) != 1:
                print(
                    f"[ERROR] Mutant {mutant.mutant_id}: expected one target snippet in {mutant.rel_path}",
                    file=sys.stderr,
                )
                return 2

            mutated_source = source.replace(mutant.original, mutant.mutated, 1)
            try:
                target_file.write_text(mutated_source, encoding="utf-8")
                proc = run_pytest(args.python, root, mutant.test_target)
            finally:
                target_file.write_text(source, encoding="utf-8")

            if proc.returncode == 1 and f"FAILED {mutant.test_target}" in proc.stdout:
                status = "KILLED (测试成功拦截)"
                print(f"[KILLED]   {mutant.mutant_id} -> {mutant.test_target} failed as expected")
            elif proc.returncode:
                print(proc.stdout, proc.stderr, file=sys.stderr)
                return 2
            else:
                status = "SURVIVED (疑似空壳假测试)"
                survived += 1
                print(
                    f"[SURVIVED] {mutant.mutant_id} -> {mutant.test_target} STILL PASSED!",
                    file=sys.stderr,
                )
            results.append((mutant, status))

    if args.report:
        lines = [
            "# 变异测试验证报告（防 AI 空壳假测试）",
            "",
            "| 变异编号 | 归属 | 故意破坏点 | 目标测试套件 | 结果 |",
            "| --- | --- | --- | --- | --- |",
        ]
        for mutant, status in results:
            lines.append(
                f"| `{mutant.mutant_id}` | {mutant.owner} | {mutant.description} "
                f"| `{mutant.test_target}` | {status} |"
            )
        lines.append("")
        lines.append(f"- 汇总：{len(results) - survived}/{len(results)} 变异体被测试成功击杀。")
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Mutation report written to {report_path}")

    if survived > 0:
        print(f"[FAIL] {survived} mutant(s) survived!", file=sys.stderr)
        return 1
    print(f"[OK] All {len(results)}/{len(results)} mutants killed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
