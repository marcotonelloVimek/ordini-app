"""Motori dell'archivio, copiati da Collaudi (collaudi/archivio.py): Turso via HTTP oppure SQLite locale.

Su Streamlit Community Cloud il disco non è permanente, quindi i dati vanno su Turso.
In locale, senza credenziali Turso, si usa il file SQLite.
"""
from __future__ import annotations

import base64
import json
import sqlite3
import threading
import time
from pathlib import Path


def _j(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


class DBError(RuntimeError):
    """Errore dell'archivio, con un messaggio da mostrare all'utente."""


# ====================================================================== motori
class _Locale:
    kind = "locale"

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.descr = self.path

    def run(self, stmts, tx: bool = False) -> list[list[dict]]:
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=30000")
            if tx:
                c.execute("BEGIN IMMEDIATE")
            out = []
            for sql, p in stmts:
                cur = c.execute(sql, tuple(p or ()))
                out.append([dict(r) for r in cur.fetchall()] if cur.description else [])
            if tx:
                c.execute("COMMIT")
            return out
        except sqlite3.Error as e:
            if tx and c.in_transaction:
                c.execute("ROLLBACK")
            raise DBError(f"Errore del database: {e}") from e
        finally:
            c.close()


class _Turso:
    """Client minimo per l'API HTTP di Turso (Hrana v2, /v2/pipeline). Solo dipendenza: requests."""
    kind = "turso"

    def __init__(self, url: str, token: str, timeout: float = 30):
        import requests
        u = url.strip()
        for a, b in (("libsql://", "https://"), ("wss://", "https://"), ("ws://", "http://")):
            if u.startswith(a):
                u = b + u[len(a):]
        if not u.startswith(("http://", "https://")):
            u = "https://" + u
        self.base = u.rstrip("/")
        self.descr = self.base.replace("https://", "")
        self._rq = requests
        self._headers = {"Authorization": f"Bearer {token.strip()}", "Content-Type": "application/json"}
        self._tl = threading.local()  # una sessione HTTP per thread (Streamlit serve ogni utente in un thread)
        self.timeout = timeout

    @property
    def s(self):
        if getattr(self._tl, "s", None) is None:
            self._tl.s = self._rq.Session()
            self._tl.s.headers.update(self._headers)
        return self._tl.s

    @staticmethod
    def _arg(v):
        if v is None:
            return {"type": "null"}
        if isinstance(v, bool):
            return {"type": "integer", "value": str(int(v))}
        if isinstance(v, int):
            return {"type": "integer", "value": str(v)}
        if isinstance(v, float):
            return {"type": "float", "value": v}
        if isinstance(v, (bytes, bytearray)):
            return {"type": "blob", "base64": base64.b64encode(bytes(v)).decode()}
        return {"type": "text", "value": str(v)}

    @staticmethod
    def _val(v):
        t = v.get("type")
        if t == "null":
            return None
        if t == "integer":
            return int(v["value"])
        if t == "float":
            return float(v["value"])
        if t == "blob":
            return base64.b64decode(v.get("base64", ""))
        return v.get("value")

    def _rows(self, res) -> list[dict]:
        if not res:
            return []
        cols = [c.get("name") for c in res.get("cols", [])]
        return [dict(zip(cols, (self._val(x) for x in r))) for r in res.get("rows", [])]

    def _post(self, body, retry: bool):
        for att in range(2 if retry else 1):
            try:
                r = self.s.post(self.base + "/v2/pipeline", data=_j(body), timeout=self.timeout)
            except (self._rq.ConnectionError, self._rq.Timeout) as e:
                if retry and att == 0:
                    time.sleep(0.6)
                    continue
                raise DBError(f"Turso non raggiungibile ({self.descr}): {e}") from e
            if r.status_code in (401, 403):
                raise DBError("Turso ha rifiutato il token: controlla [turso] token nei Secrets dell'app.")
            if r.status_code == 404:
                raise DBError(f"Database Turso non trovato: controlla [turso] url ({self.descr}).")
            if r.status_code >= 500 and retry and att == 0:
                time.sleep(0.6)
                continue
            if r.status_code != 200:
                raise DBError(f"Turso ha risposto {r.status_code}: {r.text[:300]}")
            return r.json()
        raise DBError("Turso non ha risposto.")

    def run(self, stmts, tx: bool = False) -> list[list[dict]]:
        st_ = [{"sql": sql, "args": [self._arg(a) for a in (p or ())]} for sql, p in stmts]
        if not st_:
            return []
        if not tx:
            sola_lettura = all(s["sql"].lstrip().upper().startswith(("SELECT", "CREATE")) for s in st_)
            data = self._post({"requests": [{"type": "execute", "stmt": s} for s in st_] + [{"type": "close"}]},
                              retry=sola_lettura)
            out = []
            for res in data.get("results", [])[:len(st_)]:
                if res.get("type") != "ok":
                    raise DBError("Errore Turso: " + str((res.get("error") or {}).get("message", res)))
                out.append(self._rows(res["response"].get("result")))
            return out
        # transazione: BEGIN, istruzioni (ognuna solo se la precedente è riuscita), COMMIT, ROLLBACK se qualcosa fallisce
        steps = [{"stmt": {"sql": "BEGIN"}}]
        for i, s in enumerate(st_):
            steps.append({"stmt": s, "condition": {"type": "ok", "step": i}})
        n = len(steps)
        steps.append({"stmt": {"sql": "COMMIT"}, "condition": {"type": "ok", "step": n - 1}})
        steps.append({"stmt": {"sql": "ROLLBACK"}, "condition": {"type": "not", "cond": {"type": "ok", "step": n}}})
        data = self._post({"requests": [{"type": "batch", "batch": {"steps": steps}}, {"type": "close"}]}, retry=False)
        res = data.get("results", [{}])[0]
        if res.get("type") != "ok":
            raise DBError("Errore Turso: " + str((res.get("error") or {}).get("message", res)))
        br = res["response"]["result"]
        errs = [e for e in br.get("step_errors", []) if e]
        if errs:
            raise DBError("Salvataggio annullato, nessuna modifica scritta: " + str(errs[0].get("message", errs[0])))
        return [self._rows(r) for r in br.get("step_results", [])[1:n]]
