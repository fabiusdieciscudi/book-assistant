#!/usr/bin/env python3
"""
Copia label, milestone e issue (con i commenti) da un repo GitHub a un altro,
mantenendo l'ordine e i numeri delle issue.

- Il repo sorgente viene solo letto: nessuna modifica, nessuna cancellazione.
- Nel repo destinazione crea soltanto: mai cancellazioni.
- I numeri tra issue e PR sono condivisi: per i numeri che nel sorgente sono PR
  (o issue cancellate) crea un'issue segnaposto chiusa, così i numeri restano allineati.
- Le @menzioni vengono neutralizzate (nessuno riceve notifiche).
- Se si interrompe (rate limit, Ctrl-C...), rilancialo: riprende da dove era rimasto.

Uso:
    ./copia-issue.py OWNER/REPO-VECCHIO OWNER/REPO-NUOVO --dry-run   # prova, non scrive nulla
    ./copia-issue.py OWNER/REPO-VECCHIO OWNER/REPO-NUOVO

Requisiti: gh autenticato (gh auth login).
"""
import argparse
import json
import re
import subprocess
import sys
import time

# GitHub limita le scritture a ~500/ora: 8 secondi tra una e l'altra stanno sotto il limite.
WRITE_INTERVAL = 8.0
DRY = False
_last_write = 0.0


def gh(method, path, body=None):
    global _last_write
    is_write = method != "GET"
    if is_write:
        if DRY:
            print(f"    [dry-run] {method} {path}")
            return {}
        wait = WRITE_INTERVAL - (time.monotonic() - _last_write)
        if wait > 0:
            time.sleep(wait)
    cmd = ["gh", "api", "-X", method, path, "-H", "Accept: application/vnd.github+json"]
    data = None
    if body is not None:
        cmd += ["--input", "-"]
        data = json.dumps(body)
    for attempt in range(10):
        r = subprocess.run(cmd, input=data, capture_output=True, text=True)
        if is_write:
            _last_write = time.monotonic()
        if r.returncode == 0:
            return json.loads(r.stdout) if r.stdout.strip() else {}
        err = (r.stderr + r.stdout).lower()
        if "rate limit" in err or "abuse" in err or "429" in err:
            delay = 60 * (attempt + 1)
            print(f"    rate limit, attendo {delay}s...", file=sys.stderr)
            time.sleep(delay)
            continue
        sys.exit(f"Errore su {method} {path}:\n{r.stderr}")
    sys.exit("Troppi rate limit: rilancia più tardi, lo script riprende da dove era rimasto.")


def get_all(path):
    sep = "&" if "?" in path else "?"
    out, page = [], 1
    while True:
        items = gh("GET", f"{path}{sep}per_page=100&page={page}")
        out += items
        if len(items) < 100:
            return out
        page += 1


def normalize(repo):
    """Accetta OWNER/REPO, https://github.com/OWNER/REPO(.git) o git@github.com:OWNER/REPO.git."""
    m = re.search(r"(?:github\.com[:/])?([^/:\s]+/[^/\s]+?)(?:\.git)?/?$", repo.strip())
    if not m:
        sys.exit(f"Repo non valido: {repo} (usa OWNER/REPO)")
    return m.group(1)


def quiet(text):
    """Neutralizza le @menzioni inserendo uno zero-width space dopo la @."""
    return re.sub(r"(?<![\w`/])@(?=[A-Za-z0-9])", "@​", text or "")


def main():
    global DRY, WRITE_INTERVAL
    p = argparse.ArgumentParser()
    p.add_argument("src", help="OWNER/REPO sorgente")
    p.add_argument("dst", help="OWNER/REPO destinazione")
    p.add_argument("--dry-run", action="store_true", help="mostra cosa farebbe, senza scrivere")
    p.add_argument("--interval", type=float, default=WRITE_INTERVAL, help="secondi tra le scritture")
    a = p.parse_args()
    DRY, WRITE_INTERVAL = a.dry_run, a.interval
    src, dst = normalize(a.src), normalize(a.dst)

    for repo in (src, dst):
        r = subprocess.run(["gh", "api", f"repos/{repo}"], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"Non trovo il repo '{repo}' (non esiste, oppure l'account con cui gh è "
                     f"autenticato non vi ha accesso). Controlla con: gh repo view {repo}")

    # --- Raccolta dati dal sorgente ---------------------------------------------
    print(f"Leggo {src}...")
    src_labels = get_all(f"repos/{src}/labels")
    src_ms = sorted(get_all(f"repos/{src}/milestones?state=all"), key=lambda m: m["number"])
    items = get_all(f"repos/{src}/issues?state=all&sort=created&direction=asc")
    issues = {i["number"]: i for i in items if "pull_request" not in i}
    if not issues:
        sys.exit("Nessuna issue nel repo sorgente.")
    last = max(issues)

    newest = gh("GET", f"repos/{dst}/issues?state=all&sort=created&direction=desc&per_page=1")
    dst_max = newest[0]["number"] if newest else 0
    start = max(dst_max, 1)

    n_comments = sum(issues[n]["comments"] for n in issues if n >= start)
    n_closed = sum(1 for n in range(start, last + 1) if n not in issues or issues[n]["state"] == "closed")
    writes = (last - start + 1) + n_comments + n_closed + len(src_labels) + len(src_ms)
    print(f"  {len(issues)} issue, {last - len(issues)} numeri da coprire con segnaposto, "
          f"{len(src_ms)} milestone, {len(src_labels)} label")
    print(f"  ~{writes} scritture, tempo stimato ~{writes * WRITE_INTERVAL / 3600:.1f} ore")
    if dst_max:
        print(f"  {dst} ha già issue fino al #{dst_max}: riprendo da lì.")

    # --- Label --------------------------------------------------------------
    have = {l["name"] for l in get_all(f"repos/{dst}/labels")}
    for l in src_labels:
        if l["name"] not in have:
            print(f"Label: {l['name']}")
            gh("POST", f"repos/{dst}/labels",
               {"name": l["name"], "color": l["color"], "description": l.get("description") or ""})

    # --- Milestone (in ordine di numero) --------------------------------------
    dst_ms = {m["title"]: m["number"] for m in get_all(f"repos/{dst}/milestones?state=all")}
    ms_map = {}
    for m in src_ms:
        if m["title"] not in dst_ms:
            print(f"Milestone: {m['title']}")
            body = {"title": m["title"], "state": m["state"], "description": m.get("description") or ""}
            if m.get("due_on"):
                body["due_on"] = m["due_on"]
            created = gh("POST", f"repos/{dst}/milestones", body)
            dst_ms[m["title"]] = created.get("number")
        ms_map[m["number"]] = dst_ms[m["title"]]

    # --- Issue, in ordine di numero ------------------------------------------
    for n in range(start, last + 1):
        si = issues.get(n)
        if si:
            title = si["title"]
            body = si.get('body') or ""
            body = (f"> _Copied from `{src}#{n}` — opened by @​{si['user']['login']} "
                    f"on {si['created_at'][:10]}_\n\n{quiet(si.get('body'))}")
        else:
            title = f"Placeholder #{n}"
            body = f"Number reserved to stay aligned with `{src}` (there it is a pull request or a deleted issue)."

        if n <= dst_max:
            # Ripresa: l'issue esiste già, controllo che sia la nostra e completo i commenti mancanti
            di = gh("GET", f"repos/{dst}/issues/{n}")
            if di["title"] != title:
                sys.exit(f"#{n} in {dst} non corrisponde ('{di['title']}' invece di '{title}'): mi fermo.")
            done = di["comments"]
            print(f"#{n} già presente, riprendo ({done} commenti già copiati)")
        else:
            print(f"#{n} {'' if si else '[segnaposto] '}{title}")
            payload = {"title": title, "body": body}
            if si:
                payload["labels"] = [l["name"] for l in si["labels"]]
                if si.get("milestone") and ms_map.get(si["milestone"]["number"]):
                    payload["milestone"] = ms_map[si["milestone"]["number"]]
                if si.get("type"):
                    payload["type"] = si["type"]["name"]
            created = gh("POST", f"repos/{dst}/issues", payload)
            if not DRY and created["number"] != n:
                sys.exit(f"Creata #{created['number']} invece di #{n}: numerazione disallineata, mi fermo.")
            done = 0

        if si and si["comments"] > done:
            for c in get_all(f"repos/{src}/issues/{n}/comments")[done:]:
                gh("POST", f"repos/{dst}/issues/{n}/comments",
                    {"body": c.get('body') or ""})

        if not si:
            gh("PATCH", f"repos/{dst}/issues/{n}", {"state": "closed", "state_reason": "not_planned"})
        elif si["state"] == "closed":
            gh("PATCH", f"repos/{dst}/issues/{n}",
               {"state": "closed", "state_reason": si.get("state_reason") or "completed"})

    print("Fatto.")


if __name__ == "__main__":
    main()
