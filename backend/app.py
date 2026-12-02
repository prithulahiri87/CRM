"""Salesforce-style admin console for the education portal."""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from backend.data import (
    AdminError,
    add_lesson_file,
    create_module,
    create_school,
    create_student,
    curriculum_page,
    global_search,
    knowledge_catalog,
    knowledge_target,
    list_modules,
    list_schools,
    list_students,
    module_record,
    object_directory,
    school_record,
    shell_status,
    simple_list,
    student_record,
    update_enrollment,
    update_module,
    update_progress,
    update_school,
    update_student,
)
from backend.vectors import index_document, list_indexed

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=str(ROOT / "templates"))
app = FastAPI(title="TechLearn Academy")
app.mount("/assets", StaticFiles(directory=str(ROOT / "static" / "assets")), name="assets")
app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")

ICONS = {
    "grid": "90736.svg",
    "users": "4cd53.svg",
    "book": "5c1be.svg",
    "file": "9bfbf.svg",
    "chart": "61990.svg",
    "card": "d0a25.svg",
    "spark": "58e10.svg",
    "settings": "1f902.svg",
}
NAV = [
    ("All Objects", "/admin", "grid", "objects"),
    ("Student Management", "/admin/students", "users", "students"),
    ("Curriculum", "/admin/curriculum", "book", "curriculum"),
    ("Knowledge Studio", "/admin/files", "file", "files"),
    ("Student Progress", "/admin/progress", "chart", "progress"),
    ("Billing", "/admin/schools", "card", "schools"),
    ("Prompt & Agent Studio", "/admin/prompts", "spark", "prompts"),
    ("Setup & Activity", "/admin/setup", "settings", "setup"),
]


def _notice(request: Request) -> str:
    return request.query_params.get("notice") or ""


def _redirect(url: str, notice: str = "") -> RedirectResponse:
    if notice:
        join = "&" if "?" in url else "?"
        url = f"{url}{join}notice={quote(notice)}"
    return RedirectResponse(url, status_code=303)


def _page(request: Request, template: str, active: str, with_chunks: bool = False, **context):
    status = shell_status(with_chunks=with_chunks)
    context.update(
        {
            "request": request,
            "nav": NAV,
            "icons": ICONS,
            "active": active,
            "status": status,
            "notice": _notice(request),
        }
    )
    return templates.TemplateResponse(request, template, context)


@app.get("/")
def root():
    return RedirectResponse("/admin", status_code=307)


@app.get("/admin")
def objects(request: Request):
    return _page(request, "objects.html", "objects", groups=object_directory())


@app.get("/admin/curriculum")
def curriculum(request: Request):
    return _page(request, "curriculum.html", "curriculum", curriculum=curriculum_page())


@app.get("/admin/setup")
def setup(request: Request):
    return _page(request, "setup.html", "setup", with_chunks=True)


@app.get("/admin/api/search")
def search_api(q: str = ""):
    return {"results": global_search(q)}


@app.get("/admin/search")
def search_page(request: Request, q: str = ""):
    return _page(request, "search.html", "objects", query=q, results=global_search(q))


@app.get("/admin/students")
def students(request: Request, q: str = ""):
    return _page(request, "list.html", "students", listing=list_students(q), kind="students")


@app.post("/admin/students")
def students_create(
    first_name: str = Form(""),
    last_name: str = Form(""),
    account_id: str = Form(""),
    grade_level: str = Form(""),
    enrollment_status: str = Form("Applicant"),
):
    try:
        student_id = create_student(
            {
                "first_name": first_name,
                "last_name": last_name,
                "account_id": account_id,
                "grade_level": grade_level,
                "enrollment_status": enrollment_status,
            }
        )
    except AdminError as exc:
        return _redirect("/admin/students", str(exc))
    return _redirect(f"/admin/students/{student_id}", "Student created.")


@app.get("/admin/students/{student_id}")
def student(request: Request, student_id: str):
    record = student_record(student_id)
    if record is None:
        return _page(request, "missing.html", "students", label="Student")
    return _page(request, "record.html", "students", record=record)


@app.post("/admin/students/{student_id}")
async def student_save(student_id: str, request: Request):
    return await _save(request, f"/admin/students/{student_id}", lambda form: update_student(student_id, form))


@app.post("/admin/students/{student_id}/enrollments/{enrollment_id}")
def student_enrollment(student_id: str, enrollment_id: str, status: str = Form("")):
    try:
        update_enrollment(student_id, enrollment_id, status)
    except AdminError as exc:
        return _redirect(f"/admin/students/{student_id}", str(exc))
    return _redirect(f"/admin/students/{student_id}", "Enrollment updated.")


@app.post("/admin/students/{student_id}/progress/{progress_id}")
def student_progress(student_id: str, progress_id: str, status: str = Form("")):
    try:
        update_progress(progress_id, status, student_id=student_id)
    except AdminError as exc:
        return _redirect(f"/admin/students/{student_id}", str(exc))
    return _redirect(f"/admin/students/{student_id}", "Progress updated.")


@app.get("/admin/schools")
def schools(request: Request, q: str = ""):
    return _page(request, "list.html", "schools", listing=list_schools(q), kind="schools")


@app.post("/admin/schools")
def schools_create(
    name: str = Form(""),
    phone: str = Form(""),
    billing_city: str = Form(""),
    billing_state: str = Form(""),
):
    try:
        school_id = create_school(
            {"name": name, "phone": phone, "billing_city": billing_city, "billing_state": billing_state}
        )
    except AdminError as exc:
        return _redirect("/admin/schools", str(exc))
    return _redirect(f"/admin/schools/{school_id}", "School created.")


@app.get("/admin/schools/{school_id}")
def school(request: Request, school_id: str):
    record = school_record(school_id)
    if record is None:
        return _page(request, "missing.html", "schools", label="School")
    return _page(request, "record.html", "schools", record=record)


@app.post("/admin/schools/{school_id}")
async def school_save(school_id: str, request: Request):
    return await _save(request, f"/admin/schools/{school_id}", lambda form: update_school(school_id, form))


@app.get("/admin/modules")
def modules(request: Request, q: str = ""):
    return _page(request, "list.html", "curriculum", listing=list_modules(q), kind="modules")


@app.post("/admin/modules")
def modules_create(
    offering_id: str = Form(""),
    title: str = Form(""),
    summary: str = Form(""),
):
    try:
        module_id = create_module({"offering_id": offering_id, "title": title, "summary": summary})
    except AdminError as exc:
        return _redirect("/admin/modules", str(exc))
    return _redirect(f"/admin/modules/{module_id}", "Module created.")


@app.get("/admin/modules/{module_id}")
def module(request: Request, module_id: str, chunk_q: str = ""):
    record = module_record(module_id, chunk_q)
    if record is None:
        return _page(request, "missing.html", "curriculum", label="Module")
    return _page(request, "record.html", "curriculum", record=record)


@app.post("/admin/modules/{module_id}")
async def module_save(module_id: str, request: Request):
    return await _save(request, f"/admin/modules/{module_id}", lambda form: update_module(module_id, form))


@app.post("/admin/modules/{module_id}/progress/{progress_id}")
def module_progress(module_id: str, progress_id: str, status: str = Form("")):
    try:
        update_progress(progress_id, status, module_id=module_id)
    except AdminError as exc:
        return _redirect(f"/admin/modules/{module_id}", str(exc))
    return _redirect(f"/admin/modules/{module_id}", "Progress updated.")


@app.post("/admin/modules/{module_id}/files")
def module_file(
    module_id: str,
    lesson_id: str = Form(""),
    kind: str = Form("file"),
    file_name: str = Form(""),
    storage_uri: str = Form(""),
):
    try:
        add_lesson_file(
            module_id,
            {"lesson_id": lesson_id, "kind": kind, "file_name": file_name, "storage_uri": storage_uri},
        )
    except AdminError as exc:
        return _redirect(f"/admin/modules/{module_id}", str(exc))
    return _redirect(f"/admin/modules/{module_id}", "File pointer saved.")


@app.get("/admin/{kind}")
def object_list(request: Request, kind: str, q: str = ""):
    listing = simple_list(kind, q)
    if listing is None:
        return _page(request, "missing.html", "objects", label="Object")
    active = kind if kind in {item[3] for item in NAV} else "objects"
    extra = {}
    if kind == "files":
        extra["catalog"] = knowledge_catalog()
        extra["indexed"] = list_indexed()
    return _page(request, "list.html", active, listing=listing, kind=kind, **extra)


@app.post("/admin/files/upload")
async def files_upload(
    request: Request,
    board_id: str = Form(""),
    class_id: str = Form(""),
    module_id: str = Form(""),
    upload: UploadFile = File(...),
):
    if not _same_origin(request):
        return _redirect("/admin/files", "Upload was rejected.")
    try:
        data = await upload.read(20 * 1024 * 1024 + 1)
        target = knowledge_target(board_id, class_id, module_id)
        saved = index_document(target, upload.filename, data)
    except AdminError as exc:
        return _redirect("/admin/files", str(exc))
    except Exception:
        log.exception("Knowledge upload failed")
        return _redirect("/admin/files", "The file could not be added to the vector index.")
    finally:
        await upload.close()
    return _redirect(
        "/admin/files",
        f"Created {saved['chunks']} vectors in Qdrant for {saved['module_title']}.",
    )


def _same_origin(request: Request) -> bool:
    host = request.headers.get("host") or ""
    expected = f"{request.url.scheme}://{host}"
    origin = request.headers.get("origin")
    if origin:
        return origin == expected
    referer = request.headers.get("referer") or ""
    return referer.startswith(expected + "/")


async def _save(request: Request, url: str, writer):
    form = dict(await request.form())
    try:
        writer(form)
    except AdminError as exc:
        return _redirect(url, str(exc))
    return _redirect(url, "Record saved.")
