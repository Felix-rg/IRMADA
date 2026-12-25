"""Run with pytest, pgserver and httpx installed. Uses a disposable PostgreSQL cluster."""
from io import BytesIO
from pathlib import Path

import pgserver
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from reports import workbook_response


def test_app(tmp_path, monkeypatch):
    server = pgserver.get_server(tmp_path)
    monkeypatch.setenv("SESSION_SECRET", "local-test")
    monkeypatch.setenv("ADMIN_PASSWORD", "local-test")
    monkeypatch.setenv("DATABASE_URL", server.get_uri())
    import main
    with main.db() as conn:
        conn.execute(Path("schema.sql").read_text())
        conn.execute(Path("auth.sql").read_text())
    c = TestClient(main.app, base_url="https://testserver", follow_redirects=False)
    assert c.get("/login").status_code == 200
    assert c.get("/export_maal").status_code == 303
    assert c.post("/hapus_fitrah/1").status_code == 303
    assert c.post("/login", data=dict(username="admin",password="local-test")).headers["location"] == "/"
    monkeypatch.setenv("RECOVERY_CODES", "test-recovery-1234567890")
    other = TestClient(main.app, base_url="https://testserver", follow_redirects=False)
    assert other.get("/lupa-sandi").status_code == 200
    reset = dict(code="test-recovery-1234567890",password="test password 12345",confirmation="test password 12345")
    assert "salah" in other.post("/lupa-sandi",data=reset | {"code":"wrong"}).text
    assert "cocok" in other.post("/lupa-sandi",data=reset | {"confirmation":"different"}).text
    assert other.post("/lupa-sandi",data=reset).headers["location"] == "/login?reset=1"
    assert "sudah digunakan" in other.post("/lupa-sandi",data=reset).text
    assert c.get("/laporan").headers["location"] == "/login"
    assert c.post("/login",data=dict(username="admin",password="local-test")).headers["location"] == "/login?error=1"
    assert c.post("/login",data=dict(username="admin",password=reset["password"])).headers["location"] == "/"
    codes = [f"test-recovery-{i:010d}" for i in range(5)]
    monkeypatch.setenv("RECOVERY_CODES", " ".join(codes))
    assert not main.auth.parse_recovery_input(codes[0]+" wrong", codes)
    assert not main.auth.parse_recovery_input("A"*24, codes)
    assert main.auth.parse_recovery_input("".join(codes), codes) == codes
    assert main.auth.parse_recovery_input(codes[1], codes) == [codes[1]]
    pasted = 'RECOVERY_CODES="' + " ".join(codes) + '"'
    assert other.post("/lupa-sandi",data=reset | {"code":pasted}).status_code == 303
    assert "sudah digunakan" in other.post("/lupa-sandi",data=reset | {"code":codes[0]}).text
    assert other.post("/lupa-sandi",data=reset | {"code":pasted}).status_code == 303
    with main.db() as conn:
        assert conn.execute("SELECT count(*) FROM used_recovery_codes").fetchone()[0] == 3
    assert c.post("/login",data=dict(username="admin",password=reset["password"])).headers["location"] == "/"
    common = dict(nama="=1+2",nik="0012345678901234",rt="01",rw="02",tanggal="2026-03-08",
                  alamat="lainnya",alamat_manual="Desa",kategori="perorangan",kecamatan="ABC")
    for table, extra in [
        ("fitrah",dict(jiwa="lainnya",jiwa_manual="2",bungkus=2)),
        ("maal",dict(jenis="Infaq",nominal_select=75000)),
        ("penyaluran",dict(jumlah_bungkus=1,kategori="Fakir")),
    ]:
        data = common | extra
        assert c.post("/"+table,data=data).status_code == 303
        assert c.post("/edit_"+table+"/1",data=data).status_code == 303
        ws = load_workbook(BytesIO(c.get("/export_"+table).content)).active
        if table == "maal":
            assert ws["J6"].value == 75000 and ws["D6"].data_type == "s"
        else:
            assert ws["C5"].value == common["nik"] and ws["E5"].value == "01"
            assert ws["B5"].data_type == "s" and ws["D5"].value == "Desa"
            assert ws["I5" if table=="fitrah" else "H5"].value == (6 if table=="fitrah" else 3)
    for page in ("","audit_beras","audit_uang","laporan","penyaluran","fitrah","maal","static/logo.jpeg"):
        assert c.get("/"+page).status_code == 200
    assert "75.000" in c.get("/laporan").text
    for table in main.FIELDS:
        assert c.get("/hapus_"+table+"/1").status_code == 405
        assert c.post("/hapus_"+table+"/1").status_code == 303
        with main.db() as conn:
            assert conn.execute(f"select count(*) from {table}").fetchone()[0] == 0


def test_overflow():
    row = dict(nama="Test",nik="",alamat="Desa",rt="01",rw="01",kecamatan="",jiwa=1,
               bungkus=1,jumlah_bungkus=1,tanda_tangan="",tanggal="2026-03-08",
               jam="09:00",kategori="perorangan",jenis="Infaq",nominal=1000)
    for t,limit in (("penyaluran",100),("fitrah",250),("maal",1000)):
        wb = load_workbook(BytesIO(workbook_response(t,[row]*(limit+1)).body))
        if t=="maal":
            assert wb.active["O21"].value == "=SUM(J6:J1006)"
        else:
            assert "Banyumas" in wb.active[f"G{limit+5}"].value
            assert wb.worksheets[1]["A5"].value == limit+1
