#!/usr/bin/env python3
"""skill-keeper: track where each skill came from and update it from that source only.

Data lives in ~/.claude/skill-keeper/ (outside the skill, so updating the skill never wipes it):
  registry.json   one entry per skill: type + source + last synced state
  backups/        copy of a skill folder before every update
  log.md          every action, newest last
  report.md       last run: what updated, what is waiting for the user, what failed
  distractions.md notes model-router writes when a skill got in the way

Commands:
  python keeper.py init                 build/refresh registry from ~/.claude/skills
  python keeper.py check                look for updates, change nothing
  python keeper.py run                  apply safe updates, hold risky ones  (the daily task)
  python keeper.py approve <name>       apply a held update for one skill
  python keeper.py add <name> --repo owner/repo --path dir/in/repo [--branch main]
  python keeper.py mark <name> own|unknown|ignore
  python keeper.py status               print the registry
"""
import argparse, datetime, hashlib, io, json, os, shutil, subprocess, sys, urllib.request, zipfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HOME = Path.home()
SKILLS = HOME / ".claude" / "skills"
DATA = HOME / ".claude" / "skill-keeper"
REG = DATA / "registry.json"
BACKUPS = DATA / "backups"
LOG = DATA / "log.md"
REPORT = DATA / "report.md"
# Optional: folders that hold .zip copies of skills, kept in sync after updates.
# Set SKILL_KEEPER_ZIP_DIRS to a list separated by os.pathsep. The first one holds your own skills.
ZIP_DIRS = [Path(p).expanduser() for p in os.environ.get("SKILL_KEEPER_ZIP_DIRS", "").split(os.pathsep) if p.strip()]

# Anything executable that changes in an update is held for the user's yes.
RISKY_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".ps1", ".bat", ".cmd", ".exe", ".dll", ".vbs"}
SKIP_DIRS = {".git", "__pycache__", "node_modules"}

# Known sources, used by `init` to pre-fill the registry.
ANTHROPIC = ["algorithmic-art", "brand-guidelines", "canvas-design", "claude-api", "doc-coauthoring", "docx",
             "frontend-design", "internal-comms", "mcp-builder", "pdf", "pptx", "skill-creator",
             "slack-gif-creator", "theme-factory", "web-artifacts-builder", "webapp-testing", "xlsx"]
NEXTLEVEL = ["banner-design", "brand", "design", "design-system", "slides", "ui-styling"]

NOW = datetime.datetime.now()
STAMP = NOW.strftime("%Y-%m-%d %H:%M")


def load():
    if REG.exists():
        return json.loads(REG.read_text(encoding="utf-8"))
    return {"skills": {}}


def save(reg):
    DATA.mkdir(parents=True, exist_ok=True)
    REG.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")


def log(msg):
    DATA.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"- {STAMP} {msg}\n")


def files_of(folder: Path):
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not (set(p.relative_to(folder).parts) & SKIP_DIRS):
            out[p.relative_to(folder).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def tree_hash(fmap):
    return hashlib.sha256(json.dumps(fmap, sort_keys=True).encode()).hexdigest()


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "skill-keeper", "Accept": "application/vnd.github+json"})
    tok = os.environ.get("GITHUB_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


_sha_cache = {}


def remote_sha(repo, branch):
    key = (repo, branch)
    if key not in _sha_cache:
        r = subprocess.run(["git", "ls-remote", f"https://github.com/{repo}.git", f"refs/heads/{branch}"],
                           capture_output=True, text=True, timeout=60,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        _sha_cache[key] = r.stdout.split()[0] if r.stdout.strip() else None
    return _sha_cache[key]


_zip_cache = {}


def fetch_subdir(repo, sha, path, dest: Path):
    """Download repo@sha once per run and extract only `path` into dest."""
    key = (repo, sha)
    if key not in _zip_cache:
        url = f"https://codeload.github.com/{repo}/zip/{sha}"
        req = urllib.request.Request(url, headers={"User-Agent": "skill-keeper"})
        with urllib.request.urlopen(req, timeout=120) as r:
            _zip_cache[key] = zipfile.ZipFile(io.BytesIO(r.read()))
    z = _zip_cache[key]
    root = z.namelist()[0].split("/")[0]
    prefix = f"{root}/{path.strip('/')}/"
    found = False
    for name in z.namelist():
        if name.startswith(prefix) and not name.endswith("/"):
            rel = name[len(prefix):]
            target = (dest / rel).resolve()
            # Refuse paths that escape the destination (zip-slip).
            if not target.is_relative_to(dest.resolve()):
                raise ValueError(f"unsafe path in archive: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
            found = True
    return found


def diff(old, new):
    added = [f for f in new if f not in old]
    removed = [f for f in old if f not in new]
    changed = [f for f in new if f in old and new[f] != old[f]]
    return added, removed, changed


def risky(paths):
    return [p for p in paths if Path(p).suffix.lower() in RISKY_EXT]


def refresh_zip(name, folder: Path):
    for d in ZIP_DIRS:
        z = d / f"{name}.zip"
        if z.exists():
            shutil.make_archive(str(z.with_suffix("")), "zip", root_dir=folder.parent, base_dir=folder.name)
            return str(z)
    return None


def install(name, staging: Path, local: Path):
    bdir = BACKUPS / name / NOW.strftime("%Y-%m-%d_%H%M")
    if local.exists():
        shutil.copytree(local, bdir, ignore=shutil.ignore_patterns(".git"))
        shutil.rmtree(local)
    shutil.copytree(staging, local)
    return bdir


# ---------- per-type handlers: return (status, detail) ----------

def handle_github(name, e, apply, force=False):
    local = SKILLS / name
    branch = e.get("branch", "main")
    # git ls-remote has no API rate limit (the REST API allows only 60 calls/hour without a token).
    sha = remote_sha(e["repo"], branch)
    if not sha:
        return "error", f"ما لقيت الفرع {branch} بـ {e['repo']}"
    local_map = files_of(local) if local.exists() else {}
    local_hash = tree_hash(local_map)
    edited_locally = e.get("local_hash") and e["local_hash"] != local_hash

    if sha == e.get("synced_sha") and not force:
        return "ok", "محدّث"

    staging = DATA / "staging" / name
    if staging.exists():
        shutil.rmtree(staging)
    if not fetch_subdir(e["repo"], sha, e["path"], staging):
        return "error", "ما قدرت نزّل الملفات من المصدر"
    new_map = files_of(staging)
    added, removed, changed = diff(local_map, new_map)

    if not (added or removed or changed):
        e.update(synced_sha=sha, local_hash=local_hash, last_check=STAMP)
        return "ok", "محدّث (نفس الملفات)"

    summary = f"+{len(added)} ~{len(changed)} -{len(removed)} ملف"
    reasons = []
    if not e.get("synced_sha"):
        reasons.append("أول مزامنة والنسخة عندك مختلفة عن المصدر")
    if edited_locally:
        reasons.append("في تعديلات محلية رح تنمسح")
    rk = risky(added + changed)
    if rk:
        reasons.append("سكربتات جديدة أو متغيّرة: " + ", ".join(rk[:5]))

    if not apply:
        return "available", summary + (" — بيحتاج موافقتك: " + "؛ ".join(reasons) if reasons else "")
    if reasons and not force:
        e["pending"] = {"sha": sha, "summary": summary, "reasons": reasons, "since": STAMP}
        return "held", summary + " — " + "؛ ".join(reasons)

    bdir = install(name, staging, local)
    new_hash = tree_hash(files_of(local))
    e.update(synced_sha=sha, local_hash=new_hash, last_check=STAMP, last_update=STAMP)
    e.pop("pending", None)
    z = refresh_zip(name, local)
    return "updated", f"{summary} (نسخة احتياط: {bdir}" + (f"؛ zip: {z}" if z else "") + ")"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")


def handle_git(name, e, apply, force=False):
    local = SKILLS / name
    if not (local / ".git").exists():
        return "error", "مو git repo"
    branch = e.get("branch") or git(local, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    f = git(local, "fetch", "origin", branch)
    if f.returncode:
        return "error", "git fetch فشل: " + f.stderr.strip()[:200]
    behind = git(local, "rev-list", "--count", f"HEAD..origin/{branch}").stdout.strip()
    if behind in ("", "0"):
        e["last_check"] = STAMP
        return "ok", "محدّث"
    names = git(local, "diff", "--name-only", f"HEAD..origin/{branch}").stdout.split()
    summary = f"{behind} commit، {len(names)} ملف"
    dirty = git(local, "status", "--porcelain", "-uno").stdout.strip()
    reasons = []
    if dirty:
        reasons.append("في تعديلات محلية على ملفات الريبو")
    rk = risky(names)
    if rk:
        reasons.append("سكربتات متغيّرة: " + ", ".join(rk[:5]))
    if not apply:
        return "available", summary + (" — بيحتاج موافقتك: " + "؛ ".join(reasons) if reasons else "")
    if reasons and not force:
        e["pending"] = {"summary": summary, "reasons": reasons, "since": STAMP}
        return "held", summary + " — " + "؛ ".join(reasons)
    old = git(local, "rev-parse", "HEAD").stdout.strip()
    m = git(local, "merge", "--ff-only", f"origin/{branch}")
    if m.returncode:
        return "error", "ما قدرت دمج: " + m.stderr.strip()[:200]
    e.update(last_check=STAMP, last_update=STAMP)
    e.pop("pending", None)
    return "updated", f"{summary} (الرجوع: git reset --hard {old[:10]})"


HANDLERS = {"github": handle_github, "git": handle_git}


def cmd_init(_):
    reg = load()
    sk = reg["skills"]
    own_zips = {p.stem.lower() for p in ZIP_DIRS[0].rglob("*.zip")} if ZIP_DIRS and ZIP_DIRS[0].exists() else set()
    for d in sorted(SKILLS.iterdir()):
        if not d.is_dir() or d.name.startswith(".") or d.name in ("synced",) or d.name.endswith("-workspace"):
            continue
        if d.name in sk:
            continue
        if (d / ".git").exists():
            sk[d.name] = {"type": "git"}
        elif d.name in ANTHROPIC:
            sk[d.name] = {"type": "github", "repo": "anthropics/skills", "branch": "main", "path": f"skills/{d.name}"}
        elif d.name in NEXTLEVEL:
            sk[d.name] = {"type": "github", "repo": "nextlevelbuilder/ui-ux-pro-max-skill", "branch": "main",
                          "path": f".claude/skills/{d.name}"}
        elif d.name.lower() in own_zips or d.name == "skill-keeper":
            sk[d.name] = {"type": "own"}
        else:
            sk[d.name] = {"type": "unknown"}
        sk[d.name]["added"] = STAMP
    save(reg)
    log("init: السجل صار فيه " + str(len(sk)) + " سكل")
    cmd_status(None)


def run_all(apply):
    reg = load()
    rows = []
    for name, e in sorted(reg["skills"].items()):
        h = HANDLERS.get(e.get("type"))
        if not h:
            continue
        if not (SKILLS / name).exists():
            rows.append((name, "error", "المجلد مو موجود"))
            continue
        try:
            st, detail = h(name, e, apply)
        except Exception as ex:
            st, detail = "error", f"{type(ex).__name__}: {ex}"[:200]
        rows.append((name, st, detail))
        if st in ("updated", "held", "error"):
            log(f"{name}: {st} — {detail}")
    save(reg)
    unknown = [n for n, e in reg["skills"].items() if e.get("type") == "unknown"]
    write_report(rows, unknown, apply)
    for r in rows:
        if r[1] != "ok":
            print(f"{r[0]}: {r[1]} — {r[2]}")
    print(f"تمام. التقرير: {REPORT}")


def write_report(rows, unknown, apply):
    lines = [f"# تقرير skill-keeper — {STAMP}", ""]
    for title, key in [("اتحدّث", "updated"), ("بيستنى موافقتك", "held"), ("في تحديث (فحص بس)", "available"),
                       ("أخطاء", "error")]:
        items = [r for r in rows if r[1] == key]
        if items:
            lines.append(f"## {title}")
            lines += [f"- **{n}**: {d}" for n, _, d in items]
            lines.append("")
    ok = [r[0] for r in rows if r[1] == "ok"]
    lines.append(f"محدّثين: {len(ok)}")
    if unknown:
        lines += ["", "## مصدرهن مو معروف (خبّرني من وين إجوا)", ", ".join(unknown)]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_approve(a):
    reg = load()
    if a.name == "all":
        for n, e in sorted(reg["skills"].items()):
            if e.get("type") in HANDLERS and (SKILLS / n).exists():
                try:
                    st, d = HANDLERS[e["type"]](n, e, True, force=True)
                except Exception as ex:
                    st, d = "error", str(ex)[:200]
                if st != "ok":
                    log(f"{n}: approve → {st} — {d}")
                    print(f"{n}: {st} — {d}")
        save(reg)
        return
    e = reg["skills"].get(a.name)
    if not e or e.get("type") not in HANDLERS:
        sys.exit(f"{a.name}: مو بالسجل أو ما إلو مصدر")
    st, detail = HANDLERS[e["type"]](a.name, e, True, force=True)
    save(reg)
    log(f"{a.name}: approve → {st} — {detail}")
    print(f"{a.name}: {st} — {detail}")


def cmd_add(a):
    reg = load()
    reg["skills"][a.name] = {"type": "github", "repo": a.repo, "branch": a.branch, "path": a.path, "added": STAMP}
    save(reg)
    log(f"{a.name}: أضفت المصدر {a.repo}/{a.path}")
    print(f"تمام، {a.name} ← {a.repo}/{a.path} ({a.branch})")


def cmd_mark(a):
    reg = load()
    reg["skills"].setdefault(a.name, {})["type"] = a.kind
    save(reg)
    print(f"{a.name} → {a.kind}")


def cmd_status(_):
    reg = load()
    for n, e in sorted(reg["skills"].items()):
        src = f"{e.get('repo','')}/{e.get('path','')}" if e.get("type") == "github" else ""
        extra = " [بيستنى موافقة]" if e.get("pending") else ""
        print(f"{n:40} {e.get('type'):8} {src}{extra}")


def main():
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("init")
    s.add_parser("check")
    s.add_parser("run")
    s.add_parser("status")
    ap = s.add_parser("approve"); ap.add_argument("name")
    ad = s.add_parser("add"); ad.add_argument("name"); ad.add_argument("--repo", required=True)
    ad.add_argument("--path", required=True); ad.add_argument("--branch", default="main")
    mk = s.add_parser("mark"); mk.add_argument("name"); mk.add_argument("kind", choices=["own", "unknown", "ignore"])
    a = p.parse_args()
    {"init": cmd_init, "check": lambda _: run_all(False), "run": lambda _: run_all(True),
     "approve": cmd_approve, "add": cmd_add, "mark": cmd_mark, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
