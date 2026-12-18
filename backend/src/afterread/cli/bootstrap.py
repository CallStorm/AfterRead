"""Create the first administrator from an operator terminal."""

import os
import sys
from getpass import getpass
from uuid import uuid4

import psycopg

from afterread.modules.accounts.credentials import hash_password, login_key, recovery_pair


def bootstrap(login_name: str, display_name: str, password: str) -> str:
    name = login_key(login_name)
    display = display_name.strip()
    if not display.isprintable() or not 1 <= len(display) <= 80:
        raise ValueError("显示名无效")
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"]) as db:
        db.execute("LOCK TABLE accounts IN EXCLUSIVE MODE")
        if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            raise RuntimeError("已有账号，初始化入口已关闭")
        encoded = hash_password(password)
        code, recovery = recovery_pair()
        owner = uuid4()
        db.execute("""
            INSERT INTO accounts
                (id, login_name, display_name, role, status, password_hash, recovery_hash,
                 auth_epoch, projection_seq, timezone)
            VALUES (%s, %s, %s, 'admin', 'active', %s, %s, 1, 0, 'Asia/Shanghai')
        """, (owner, name, display, encoded, recovery))
        db.execute("""
            INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
            VALUES (%s, %s, 'bootstrap', 'success')
        """, (owner, owner))
    return code


def main() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("请在交互式终端中创建首位管理员")
    try:
        name = input("登录名：")
        display = input("显示名：")
        password = getpass("密码（至少 12 个字符）：")
        if password != getpass("确认密码："):
            raise SystemExit("两次密码不一致")
        code = bootstrap(name, display, password)
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
    except (KeyError, psycopg.Error):
        raise SystemExit("无法初始化，请检查迁移状态与数据库连接") from None
    print("已创建首位管理员。请离线保存一次性恢复码，仅显示本次。")
    print("同时遗失密码与恢复码将无法找回书房。")
    print(code)


if __name__ == "__main__":
    main()
