import os
from datetime import date, datetime
from pathlib import Path
import auth
from zoneinfo import ZoneInfo

import psycopg
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from reports import workbook_response

ROOT = Path(__file__).resolve().parent
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")


@app.middleware("http")
async def protect(request, call_next):
    path = request.url.path
    if path not in ("/login", "/lupa-sandi") and not path.startswith("/static/"):
        if (request.session.get("user") != "admin" or not request.session.get("revision")
                or request.session["revision"] != await run_in_threadpool(auth.revision, db)):
            request.session.clear()
            return RedirectResponse("/login", 303)
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


app.add_middleware(SessionMiddleware, secret_key=os.environ["SESSION_SECRET"],
                   same_site="strict", https_only=True, max_age=8 * 3600)


def db():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10, prepare_threshold=None)


def page(request, name, **context):
    return templates.TemplateResponse(request=request, name=name + ".html", context=context)


@app.post("/login")
def login(request: Request, username: str = Form(), password: str = Form()):
    version = auth.authenticate(db, request, username, password)
    if version:
        request.session.clear()
        request.session["revision"] = version
        request.session["user"] = username
        return RedirectResponse("/", 303)
    return RedirectResponse("/login?error=1", 303)


@app.get("/lupa-sandi")
def forgot(request: Request):
    if not auth.recovery_codes():
        return page(request, "lupa-sandi", error="Pemulihan belum dikonfigurasi. Hubungi pengelola IRMADA.")
    return page(request, "lupa-sandi")


@app.post("/lupa-sandi")
def reset(request: Request, code: str = Form(""), password: str = Form(""),
          confirmation: str = Form("")):
    error = auth.recover(db, request, code.strip(), password, confirmation)
    if error:
        return page(request, "lupa-sandi", error=error)
    request.session.clear()
    return RedirectResponse("/login?reset=1", 303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", 303)


@app.get("/")
def home(request: Request):
    return page(request, "index")


@app.get("/fitrah")
@app.get("/maal")
def form(request: Request):
    return page(request, request.url.path.strip("/"))


@app.get("/login")
@app.get("/laporan")
@app.get("/audit_beras")
@app.get("/audit_uang")
@app.get("/penyaluran")
def report(request: Request):
    name = request.url.path.strip("/")
    ctx = dict(error=request.query_params.get("error"))
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        jiwa, beras, count, zakat, infaq, shodaqoh, keluar = conn.execute("""
            SELECT f.*, m.*, (SELECT coalesce(sum(jumlah_bungkus),0) FROM penyaluran)
            FROM (SELECT coalesce(sum(jiwa),0),coalesce(sum(bungkus),0),count(*) FROM fitrah) f
            CROSS JOIN (SELECT coalesce(sum(nominal) FILTER (WHERE jenis='Zakat Maal'),0),
                               coalesce(sum(nominal) FILTER (WHERE jenis='Infaq'),0),
                               coalesce(sum(nominal) FILTER (WHERE jenis='Shodaqoh'),0) FROM maal) m
        """).fetchone()
        if name == "laporan":
            ctx["fitrah"] = conn.execute("SELECT * FROM fitrah ORDER BY id DESC").fetchall()
            ctx["maal"] = conn.execute("SELECT * FROM maal ORDER BY id DESC").fetchall()
        if name == "penyaluran":
            ctx["penyaluran"] = conn.execute("SELECT * FROM penyaluran ORDER BY id DESC").fetchall()
    total = zakat + infaq + shodaqoh
    return page(request, name, **ctx, total_jiwa=jiwa, total_bungkus=beras, total_beras=beras,
                total_transaksi=count, zakat=zakat, infaq=infaq, shodaqoh=shodaqoh,
                total_maal=zakat, total_zakatmaal=zakat, total_infaq=infaq,
                total_shodaqoh=shodaqoh, total=total, total_semua=total, total_uang=total,
                total_disalurkan=keluar, sisa_beras=beras-keluar)


FIELDS = {
    "fitrah": "tanggal kategori nama nik alamat rt rw kecamatan jiwa bungkus",
    "maal": "tanggal kategori nama nik alamat rt rw kecamatan jenis nominal",
    "penyaluran": "tanggal nama nik alamat rt rw kecamatan jumlah_bungkus kategori",
}


def values(table, form, new):
    data = {}
    for key in FIELDS[table].split():
        raw = form.get(key, "").strip()
        if key == "nominal" and form.get("nominal_select") not in (None, "", "lainnya"):
            raw = form["nominal_select"]
        if raw == "lainnya" and key in ("alamat", "kecamatan", "jiwa", "bungkus"):
            raw = form.get(key + "_manual", "").strip()
        try:
            if not raw and key not in ("nik", "kecamatan"):
                raise ValueError
            if key == "tanggal":
                raw = date.fromisoformat(raw)
            if key in ("jiwa", "bungkus", "jumlah_bungkus", "nominal"):
                raw = int(raw)
                if not 0 < raw <= (999999999999999 if key == "nominal" else 2147483647):
                    raise ValueError
            if key == "jenis" and raw not in ("Zakat Maal", "Infaq", "Shodaqoh"):
                raise ValueError
            if key == "kategori" and table != "penyaluran" and raw not in ("perorangan", "instansi"):
                raise ValueError
        except ValueError:
            raise HTTPException(422, f"Periksa isian {key}") from None
        data[key] = raw
    if new and table != "penyaluran":
        data["jam"] = datetime.now(ZoneInfo("Asia/Jakarta")).strftime("%H:%M")
    return data


@app.post("/hapus_{table}/{record_id}")
def remove(table: str, record_id: int):
    if table not in FIELDS:
        raise HTTPException(404)
    with db() as conn:
        conn.execute(f"DELETE FROM {table} WHERE id=%s", (record_id,))
    return RedirectResponse("/penyaluran" if table == "penyaluran" else "/laporan", 303)


@app.post("/edit_{table}/{record_id}")
@app.post("/{table}")
async def save(request: Request, table: str):
    if table not in FIELDS:
        raise HTTPException(404)
    record_id = request.path_params.get("record_id")
    if record_id is not None and (not record_id.isdecimal() or len(record_id) > 18):
        raise HTTPException(404)
    async with request.form() as form:
        data = values(table, form, record_id is None)
    return await run_in_threadpool(write_record, table, data, int(record_id) if record_id else None)


def write_record(table, data, record_id):
    with db() as conn:
        if record_id is None:
            columns = ",".join(data)
            placeholders = ",".join(["%s"] * len(data))
            conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(data.values()))
            return RedirectResponse(f"/{table}?success=1", 303)
        assignments = ",".join(f"{key}=%s" for key in data)
        conn.execute(f"UPDATE {table} SET {assignments} WHERE id=%s", (*data.values(), record_id))
    return RedirectResponse("/penyaluran" if table == "penyaluran" else "/laporan", 303)


@app.get("/export_{table}")
def export(table: str):
    if table not in FIELDS:
        raise HTTPException(404)
    with db() as conn:
        rows = conn.cursor(row_factory=psycopg.rows.dict_row).execute(f"SELECT * FROM {table} ORDER BY rt,rw,nama,id").fetchall()
    return workbook_response(table, rows)
