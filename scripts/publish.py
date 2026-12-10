#!/usr/bin/env python3
"""Выкладывает код «Кукушки» в репозиторий на GitHub одним коммитом — через GitHub CLI,
без установленного git. Данные сайта (site/data, site/feed.xml) не трогает: их ведёт
сам робот в GitHub Actions.

Запуск:  python scripts/publish.py ["сообщение коммита"]
Нужен авторизованный gh (переменная GH_EXE — путь к нему, по умолчанию «gh»).
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GH = os.environ.get("GH_EXE", "gh")
REPO_NAME = os.environ.get("KUKUSHKA_REPO", "kukushka")
DESCRIPTION = "Кукушка — отрывной календарь анекдотов: новый анекдот каждый час"
TIMER_ENV = "kukushka-timer"
TIMER_MINUTES = 30
SKIP_DIRS = {"__pycache__", ".git"}
SKIP_PREFIXES = ("site/data/", "site/feed.xml")


def gh(*args: str, body=None, check: bool = True):
    cmd = [GH, "api", *args]
    data = None
    if body is not None:
        cmd += ["--input", "-"]
        data = json.dumps(body).encode("utf-8")
    res = subprocess.run(cmd, input=data, capture_output=True)
    if check and res.returncode != 0:
        sys.exit(f"gh api {' '.join(args)} не удалось:\n{res.stderr.decode('utf-8', 'replace')}")
    out = res.stdout.decode("utf-8", "replace").strip()
    return res.returncode, (json.loads(out) if out.startswith(("{", "[")) else out)


def local_files() -> list[Path]:
    files = []
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file() or SKIP_DIRS & set(path.relative_to(ROOT).parts):
            continue
        if rel.startswith(SKIP_PREFIXES):
            continue
        files.append(path)
    return files


def main() -> None:
    message = sys.argv[1] if len(sys.argv) > 1 else "Обновление сайта"
    _, user = gh("user")
    owner = user["login"]
    repo = f"{owner}/{REPO_NAME}"

    code, info = gh(f"repos/{repo}", check=False)
    if code != 0:
        _, info = gh("user/repos", "-X", "POST", body={
            "name": REPO_NAME, "description": DESCRIPTION, "private": False,
            "auto_init": True, "has_wiki": False, "has_projects": False,
        })
        print("Репозиторий создан:", info["html_url"])
    branch = info["default_branch"]

    # Pages должны быть включены до первого запуска workflow
    code, _ = gh(f"repos/{repo}/pages", check=False)
    if code != 0:
        gh(f"repos/{repo}/pages", "-X", "POST", body={"build_type": "workflow"})
        print("GitHub Pages включены (публикация из GitHub Actions)")

    # Окружение с таймером ожидания: на нём держится «эстафета» запусков
    # (каждый запуск назначает следующий через 30 минут, см. workflow)
    gh(f"repos/{repo}/environments/{TIMER_ENV}", "-X", "PUT", body={"wait_timer": TIMER_MINUTES})

    _, ref = gh(f"repos/{repo}/git/ref/heads/{branch}")
    head = ref["object"]["sha"]
    _, commit = gh(f"repos/{repo}/git/commits/{head}")

    tree = []
    for path in local_files():
        rel = path.relative_to(ROOT).as_posix()
        _, blob = gh(f"repos/{repo}/git/blobs", "-X", "POST", body={
            "content": base64.b64encode(path.read_bytes()).decode("ascii"), "encoding": "base64"})
        tree.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        print("  +", rel)

    _, new_tree = gh(f"repos/{repo}/git/trees", "-X", "POST",
                     body={"base_tree": commit["tree"]["sha"], "tree": tree})
    if new_tree["sha"] == commit["tree"]["sha"]:
        print("Изменений нет — выкладывать нечего.")
    else:
        _, new_commit = gh(f"repos/{repo}/git/commits", "-X", "POST",
                           body={"message": message, "tree": new_tree["sha"], "parents": [head]})
        gh(f"repos/{repo}/git/refs/heads/{branch}", "-X", "PATCH", body={"sha": new_commit["sha"]})
        print("Коммит:", new_commit["sha"][:10], "—", message)

    print("Репозиторий:", f"https://github.com/{repo}")
    print("Сайт:       ", f"https://{owner.lower()}.github.io/{REPO_NAME}/")


if __name__ == "__main__":
    main()
