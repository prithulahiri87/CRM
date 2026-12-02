"""Student, school, and module records from PostgreSQL."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime

import psycopg

from backend.chunks import count as chunk_count
from backend.chunks import index_label, search as search_chunks
from backend.db import connect

_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
STUDENT_STATUSES = ("Applicant", "Enrolled", "Waitlisted", "Withdrawn")
SCHOOL_STATUSES = ("Active", "Inactive")
ENROLLMENT_STATUSES = ("enrolled", "completed", "withdrawn")
PROGRESS_STATUSES = ("locked", "in_progress", "completed")
FILE_KINDS = ("video", "ppt", "file")
_FILE_TYPES = {
    "video": "video/mp4",
    "ppt": "application/vnd.ms-powerpoint",
    "file": "text/plain",
}


class AdminError(ValueError):
    """A rejected change. The message is safe to show in the console."""


def parse_uuid(value: str | None) -> str | None:
    text = (value or "").strip()
    return text if _UUID.match(text) else None


def _clean(value: str | None, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _required(value: str | None, limit: int, label: str) -> str:
    text = _clean(value, limit)
    if not text:
        raise AdminError(f"{label} is required.")
    return text


def _choice(value: str | None, allowed: tuple[str, ...], label: str) -> str:
    text = (value or "").strip()
    if text not in allowed:
        raise AdminError(f"{label} is not one of the allowed values.")
    return text


def _stamp(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.strftime("%d %b %Y, %I:%M %p").lstrip("0")
    if isinstance(value, date):
        return value.strftime("%d %b %Y").lstrip("0")
    return str(value)


def _tone(status: str | None) -> str:
    text = (status or "").lower()
    if text in {"active", "enrolled", "completed", "approved", "current"}:
        return "green"
    if text in {"applicant", "waitlisted", "in_progress", "assigned"}:
        return "amber"
    if text in {"withdrawn", "inactive", "locked", "draft", "archived"}:
        return "gray"
    return "blue"


def _cell(text, href: str | None = None) -> dict:
    return {"text": "—" if text in (None, "") else str(text), "href": href}


def _badge(text: str | None) -> dict:
    raw = text or "—"
    label = raw.replace("_", " ")
    return {"text": label[:1].upper() + label[1:], "tone": _tone(raw)}


def _with_conn(fn):
    conn = connect()
    try:
        result = fn(conn)
        conn.commit()
        return result
    except AdminError:
        conn.rollback()
        raise
    except psycopg.errors.UniqueViolation as exc:
        conn.rollback()
        raise AdminError("That value is already used on another record.") from exc
    except psycopg.Error as exc:
        conn.rollback()
        raise AdminError("The database rejected that change.") from exc
    finally:
        conn.close()


def _one(conn, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchone()


def _rows(conn, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchall()


def shell_status(with_chunks: bool = False) -> dict:
    def read(conn):
        database = _one(conn, "SELECT current_database() AS name")
        files = _one(conn, "SELECT COUNT(*) AS n FROM academy.lesson_files")["n"]
        latest = _one(
            conn,
            """
            SELECT GREATEST(
                (SELECT MAX(updated_at) FROM public.students),
                (SELECT MAX(updated_at) FROM public.accounts),
                (SELECT MAX(updated_at) FROM academy.module_progress)
            ) AS synced
            """,
        )
        return database["name"], files, latest["synced"] if latest else None

    name, files, synced = _with_conn(read)
    chunks = chunk_count() if with_chunks else None
    return {
        "database": name,
        "files": files,
        "chunks": chunks,
        "chunk_label": index_label(),
        "synced": _stamp(synced),
        "postgres_ok": True,
        "files_ok": True,
        "chunks_ok": chunks is not None,
    }


def counts() -> dict[str, int]:
    def read(conn):
        return dict(
            _one(
                conn,
                """
                SELECT
                  (SELECT COUNT(*) FROM public.students) AS students,
                  (SELECT COUNT(*) FROM public.accounts WHERE account_type = 'School') AS schools,
                  (SELECT COUNT(*) FROM public.teachers) AS teachers,
                  (SELECT COUNT(*) FROM academy.classes) AS classes,
                  (SELECT COUNT(*) FROM academy.enrollments) AS enrollments,
                  (SELECT COUNT(*) FROM academy.boards) AS boards,
                  (SELECT COUNT(*) FROM academy.subjects) AS subjects,
                  (SELECT COUNT(*) FROM academy.modules) AS modules,
                  (SELECT COUNT(*) FROM academy.lesson_files) AS files,
                  (SELECT COUNT(*) FROM public.documents) AS documents,
                  (SELECT COUNT(*) FROM academy.module_progress) AS progress,
                  (SELECT COUNT(*) FROM academy.assignment_submissions) AS submissions,
                  (SELECT COUNT(*) FROM academy.quiz_attempts) AS attempts,
                  (SELECT COUNT(*) FROM prompts) AS prompts
                """,
            )
        )

    return _with_conn(read)


def object_directory() -> list[dict]:
    total = counts()
    groups = [
        (
            "Student Management",
            [
                ("students", "Students", "Learner profiles, school, and curriculum enrollment", "users", total["students"]),
                ("schools", "Schools", "School accounts, campus, and billing ownership", "grid", total["schools"]),
                ("teachers", "Teachers", "Faculty profiles linked to students and classes", "users", total["teachers"]),
                ("classes", "Class Sections", "Board classes used by curriculum offerings", "book", total["classes"]),
                ("enrollments", "Enrollments", "Student enrollment in a class and subject", "users", total["enrollments"]),
            ],
        ),
        (
            "Curriculum & Knowledge",
            [
                ("boards", "Boards & Grades", "Education boards and the classes under each board", "book", total["boards"]),
                ("subjects", "Subjects", "Subject catalog used by curriculum offerings", "book", total["subjects"]),
                ("modules", "Modules", "Lessons, assignments, quizzes, and labs", "book", total["modules"]),
                ("files", "Knowledge Sources", "Video, presentation, and note files stored for lessons", "file", total["files"]),
                ("documents", "Document Versions", "Stored document metadata linked to portal records", "file", total["documents"]),
            ],
        ),
        (
            "Learning & Assessment",
            [
                ("progress", "Lesson Completion", "Module progress for each enrollment", "chart", total["progress"]),
                ("submissions", "Assignment Submissions", "Work issued when a module is completed", "chart", total["submissions"]),
                ("attempts", "Quiz Attempts", "Quiz scores recorded for an enrollment", "chart", total["attempts"]),
            ],
        ),
        (
            "AI Studio",
            [
                ("prompts", "Prompt Versions", "Saved tutor prompts from the portal", "spark", total["prompts"]),
            ],
        ),
    ]
    return [
        {
            "title": title,
            "objects": [
                {
                    "slug": slug,
                    "name": name,
                    "description": description,
                    "icon": icon,
                    "count": count,
                    "href": f"/admin/{slug}",
                }
                for slug, name, description, icon, count in objects
            ],
        }
        for title, objects in groups
    ]


def global_search(query: str) -> list[dict]:
    text = _clean(query, 80)
    if len(text) < 2:
        return []
    like = f"%{text}%"

    def read(conn):
        students = _rows(
            conn,
            """
            SELECT id, first_name, last_name, student_number
            FROM public.students
            WHERE first_name ILIKE %s OR last_name ILIKE %s OR student_number ILIKE %s
               OR (first_name || ' ' || last_name) ILIKE %s
            ORDER BY last_name, first_name
            LIMIT 6
            """,
            (like, like, like, like),
        )
        schools = _rows(
            conn,
            """
            SELECT id, name, billing_city
            FROM public.accounts
            WHERE account_type = 'School'
              AND (name ILIKE %s OR COALESCE(billing_city, '') ILIKE %s)
            ORDER BY name
            LIMIT 6
            """,
            (like, like),
        )
        modules = _rows(
            conn,
            """
            SELECT module.id, module.title, board.code AS board, school_class.grade
            FROM academy.modules AS module
            JOIN academy.offerings AS offering ON offering.id = module.offering_id
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            WHERE module.title ILIKE %s
            ORDER BY module.title
            LIMIT 6
            """,
            (like,),
        )
        return students, schools, modules

    students, schools, modules = _with_conn(read)
    results = [
        {
            "kind": "Student",
            "title": f"{row['first_name']} {row['last_name']}",
            "meta": row["student_number"],
            "href": f"/admin/students/{row['id']}",
        }
        for row in students
    ]
    results += [
        {
            "kind": "School",
            "title": row["name"],
            "meta": row["billing_city"] or "School",
            "href": f"/admin/schools/{row['id']}",
        }
        for row in schools
    ]
    results += [
        {
            "kind": "Module",
            "title": row["title"],
            "meta": f"{row['board']} · Class {row['grade']}",
            "href": f"/admin/modules/{row['id']}",
        }
        for row in modules
    ]
    return results


def _list_payload(query: str, total: int, rows: list[dict], **extra) -> dict:
    payload = {"query": query, "total": total, "shown": len(rows), "rows": rows}
    payload.update(extra)
    return payload


def list_students(query: str = "") -> dict:
    text = _clean(query, 80)

    def read(conn):
        where = ""
        params: tuple = ()
        if text:
            like = f"%{text}%"
            where = """
            WHERE s.first_name ILIKE %s OR s.last_name ILIKE %s OR s.student_number ILIKE %s
               OR a.name ILIKE %s OR (s.first_name || ' ' || s.last_name) ILIKE %s
            """
            params = (like, like, like, like, like)
        rows = _rows(
            conn,
            f"""
            SELECT s.id, s.first_name, s.last_name, s.student_number, s.enrollment_status,
                   s.updated_at, a.name AS school_name
            FROM public.students s
            LEFT JOIN public.accounts a ON a.id = s.account_id
            {where}
            ORDER BY s.last_name, s.first_name
            LIMIT 100
            """,
            params,
        )
        schools = _rows(
            conn,
            """
            SELECT id, name FROM public.accounts
            WHERE account_type = 'School' AND status = 'Active'
            ORDER BY name
            """,
        )
        total = _one(conn, "SELECT COUNT(*) AS n FROM public.students")["n"]
        return rows, schools, total

    rows, schools, total = _with_conn(read)
    return _list_payload(
        text,
        total,
        [
            {
                "href": f"/admin/students/{row['id']}",
                "title": f"{row['first_name']} {row['last_name']}",
                "code": row["student_number"],
                "status": _badge(row["enrollment_status"]),
                "owner": row["school_name"] or "—",
                "modified": _stamp(row["updated_at"]),
            }
            for row in rows
        ],
        schools=[{"id": str(row["id"]), "name": row["name"]} for row in schools],
    )


def list_schools(query: str = "") -> dict:
    text = _clean(query, 80)

    def read(conn):
        where = ""
        params: tuple = ()
        if text:
            like = f"%{text}%"
            where = "AND (a.name ILIKE %s OR COALESCE(a.billing_city, '') ILIKE %s)"
            params = (like, like)
        rows = _rows(
            conn,
            f"""
            SELECT a.id, a.name, a.status, a.billing_city, a.billing_state, a.updated_at,
                   COUNT(s.id) AS students
            FROM public.accounts a
            LEFT JOIN public.students s ON s.account_id = a.id
            WHERE a.account_type = 'School' {where}
            GROUP BY a.id
            ORDER BY a.name
            LIMIT 100
            """,
            params,
        )
        total = _one(
            conn, "SELECT COUNT(*) AS n FROM public.accounts WHERE account_type = 'School'"
        )["n"]
        return rows, total

    rows, total = _with_conn(read)
    return _list_payload(
        text,
        total,
        [
            {
                "href": f"/admin/schools/{row['id']}",
                "title": row["name"],
                "code": f"{row['students']} students",
                "status": _badge(row["status"]),
                "owner": ", ".join(part for part in (row["billing_city"], row["billing_state"]) if part) or "—",
                "modified": _stamp(row["updated_at"]),
            }
            for row in rows
        ],
    )


def list_modules(query: str = "") -> dict:
    text = _clean(query, 80)

    def read(conn):
        where = ""
        params: tuple = ()
        if text:
            like = f"%{text}%"
            where = "WHERE module.title ILIKE %s OR board.code ILIKE %s OR subject.name ILIKE %s"
            params = (like, like, like)
        rows = _rows(
            conn,
            f"""
            SELECT module.id, module.title, module.sequence_no,
                   board.code AS board, school_class.grade, subject.name AS subject,
                   (SELECT COUNT(*) FROM academy.lessons lesson WHERE lesson.module_id = module.id) AS lessons
            FROM academy.modules AS module
            JOIN academy.offerings AS offering ON offering.id = module.offering_id
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            {where}
            ORDER BY board.code, school_class.grade, subject.name, module.sequence_no
            LIMIT 100
            """,
            params,
        )
        total = _one(conn, "SELECT COUNT(*) AS n FROM academy.modules")["n"]
        offerings = _rows(
            conn,
            """
            SELECT offering.id, board.code AS board, school_class.grade, subject.name AS subject
            FROM academy.offerings AS offering
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            ORDER BY board.code, school_class.grade, subject.name
            """,
        )
        return rows, total, offerings

    rows, total, offerings = _with_conn(read)
    return _list_payload(
        text,
        total,
        [
            {
                "href": f"/admin/modules/{row['id']}",
                "title": row["title"],
                "code": f"{row['board']}-{row['grade']}-{row['sequence_no']:03d}",
                "status": _badge("Active"),
                "owner": f"{row['board']} · Class {row['grade']} · {row['subject']}",
                "modified": f"{row['lessons']} lessons",
            }
            for row in rows
        ],
        offerings=[
            {"id": str(row["id"]), "label": f"{row['board']} · Class {row['grade']} · {row['subject']}"}
            for row in offerings
        ],
    )


def _related(title: str, headers: list[str], rows: list[list[dict]]) -> dict:
    return {"title": title, "headers": headers, "rows": rows}


def _sources(files: int, chunks: int | None = None) -> list[dict]:
    return [
        {"label": "Relational data", "value": "PostgreSQL"},
        {"label": "Original files", "value": f"{files} storage pointers"},
        {
            "label": "Textbook chunks",
            "value": index_label() if chunks is None else f"{chunks} matches · {index_label()}",
        },
    ]


def student_record(student_id: str) -> dict | None:
    if not parse_uuid(student_id):
        return None

    def read(conn):
        student = _one(
            conn,
            """
            SELECT s.id, s.first_name, s.last_name, s.email, s.phone, s.program_name,
                   s.grade_level, s.enrollment_status, s.student_number, s.start_date,
                   s.created_at, s.updated_at, s.account_id, s.username, s.learner_type,
                   a.name AS school_name, board.name AS board_name
            FROM public.students s
            JOIN public.accounts a ON a.id = s.account_id
            LEFT JOIN public.boards board ON board.id = s.board_id
            WHERE s.id = %s
            """,
            (student_id,),
        )
        if student is None:
            return None
        enrollments = _rows(
            conn,
            """
            SELECT enrollment.id, enrollment.status, enrollment.created_at,
                   board.code AS board, school_class.grade, subject.name AS subject
            FROM academy.enrollments AS enrollment
            JOIN academy.offerings AS offering ON offering.id = enrollment.offering_id
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            WHERE enrollment.student_id = %s
            ORDER BY board.code, school_class.grade, subject.name
            """,
            (student_id,),
        )
        progress = _rows(
            conn,
            """
            SELECT progress.id, progress.status, progress.updated_at,
                   module.id AS module_id, module.title
            FROM academy.module_progress AS progress
            JOIN academy.enrollments AS enrollment ON enrollment.id = progress.enrollment_id
            JOIN academy.modules AS module ON module.id = progress.module_id
            WHERE enrollment.student_id = %s
            ORDER BY progress.updated_at DESC
            LIMIT 12
            """,
            (student_id,),
        )
        teachers = _rows(
            conn,
            """
            SELECT teacher.first_name, teacher.last_name,
                   school_class.name AS class_name, subject.name AS subject
            FROM public.student_teachers AS link
            JOIN public.teachers AS teacher ON teacher.id = link.teacher_id
            LEFT JOIN public.school_classes AS school_class ON school_class.id = link.class_id
            LEFT JOIN public.subjects AS subject ON subject.id = link.subject_id
            WHERE link.student_id = %s
            ORDER BY teacher.last_name
            LIMIT 12
            """,
            (student_id,),
        )
        documents = _rows(
            conn,
            """
            SELECT file_name, content_type, lake_uri, created_at
            FROM public.documents
            WHERE related_id = %s
            ORDER BY created_at DESC
            LIMIT 8
            """,
            (student_id,),
        )
        schools = _rows(
            conn,
            "SELECT id, name FROM public.accounts WHERE account_type = 'School' ORDER BY name",
        )
        return student, enrollments, progress, teachers, documents, schools

    loaded = _with_conn(read)
    if loaded is None:
        return None
    student, enrollments, progress, teachers, documents, schools = loaded
    completed = sum(1 for row in progress if row["status"] == "completed")
    activity = [
        ("Record updated", "Student fields were saved in PostgreSQL", _stamp(student["updated_at"])),
        ("Record created", f"Student number {student['student_number']}", _stamp(student["created_at"])),
    ]
    activity += [
        (
            f"Enrolled in {row['subject']}",
            f"{row['board']} Class {row['grade']} · {row['status']}",
            _stamp(row["created_at"]),
        )
        for row in enrollments
    ]
    activity += [
        (f"Progress · {row['title']}", row["status"].replace("_", " "), _stamp(row["updated_at"]))
        for row in progress[:5]
    ]
    return {
        "kind": "student",
        "id": str(student["id"]),
        "eyebrow": "STUDENT",
        "code": student["student_number"],
        "title": f"{student['first_name']} {student['last_name']}",
        "status": _badge(student["enrollment_status"]),
        "icon": "users",
        "updated": _stamp(student["updated_at"]),
        "meta": [
            ("School", student["school_name"], f"/admin/schools/{student['account_id']}"),
            ("Grade", f"Class {student['grade_level']}" if student["grade_level"] else "—", None),
            ("Program", student["program_name"] or student["board_name"] or "—", None),
            ("Started", _stamp(student["start_date"]), None),
        ],
        "stats": [
            ("Curriculum enrollments", str(len(enrollments)), "Class and subject offerings", ""),
            ("Module progress rows", str(len(progress)), f"{completed} completed", ""),
            ("Teachers", str(len(teachers)), "Assigned on this student", ""),
            ("Stored files", str(len(documents)), "Document metadata", ""),
        ],
        "related": [
            _related(
                "Curriculum enrollments",
                ["Class and subject", "Board", "Status", "Opened"],
                [
                    [
                        _cell(row["subject"]),
                        _cell(f"{row['board']} · Class {row['grade']}"),
                        {
                            "badge": _badge(row["status"]),
                            "form": _status_form(
                                f"/admin/students/{student['id']}/enrollments/{row['id']}",
                                row["status"],
                                ENROLLMENT_STATUSES,
                            ),
                        },
                        _cell(_stamp(row["created_at"])),
                    ]
                    for row in enrollments
                ],
            ),
            _related(
                "Module progress",
                ["Module", "Status", "Updated"],
                [
                    [
                        _cell(row["title"], f"/admin/modules/{row['module_id']}"),
                        {
                            "badge": _badge(row["status"]),
                            "form": _status_form(
                                f"/admin/students/{student['id']}/progress/{row['id']}",
                                row["status"],
                                PROGRESS_STATUSES,
                            ),
                        },
                        _cell(_stamp(row["updated_at"])),
                    ]
                    for row in progress
                ],
            ),
            _related(
                "Teachers",
                ["Teacher", "Class", "Subject"],
                [
                    [
                        _cell(f"{row['first_name']} {row['last_name']}"),
                        _cell(row["class_name"]),
                        _cell(row["subject"]),
                    ]
                    for row in teachers
                ],
            ),
        ],
        "fields": [
            ("First name", student["first_name"]),
            ("Last name", student["last_name"]),
            ("Student number", student["student_number"]),
            ("Enrollment status", student["enrollment_status"]),
            ("Email", student["email"] or "—"),
            ("Phone", student["phone"] or "—"),
            ("Grade", student["grade_level"] or "—"),
            ("Program", student["program_name"] or "—"),
            ("Learner type", student["learner_type"] or "—"),
            ("Username", student["username"] or "—"),
            ("School", student["school_name"]),
            ("Created", _stamp(student["created_at"])),
        ],
        "edit": {
            "action": f"/admin/students/{student['id']}",
            "fields": [
                {"name": "first_name", "label": "First name", "value": student["first_name"]},
                {"name": "last_name", "label": "Last name", "value": student["last_name"]},
                {"name": "email", "label": "Email", "value": student["email"] or ""},
                {"name": "phone", "label": "Phone", "value": student["phone"] or ""},
                {"name": "grade_level", "label": "Grade", "value": student["grade_level"] or ""},
                {"name": "program_name", "label": "Program", "value": student["program_name"] or ""},
                {"name": "enrollment_status", "label": "Enrollment status", "value": student["enrollment_status"], "options": STUDENT_STATUSES},
                {"name": "account_id", "label": "School", "value": str(student["account_id"]), "choices": [(str(row["id"]), row["name"]) for row in schools]},
            ],
        },
        "files": [_file_row(row["file_name"], row["content_type"] or "file", row["lake_uri"], row["created_at"]) for row in documents],
        "chunks": [],
        "chunk_query": "",
        "activity": activity[:8],
        "sources": _sources(len(documents)),
    }


def school_record(school_id: str) -> dict | None:
    if not parse_uuid(school_id):
        return None

    def read(conn):
        school = _one(
            conn,
            """
            SELECT id, name, account_type, website, phone, billing_city, billing_state,
                   billing_country, annual_enrollment, status, description, created_at, updated_at
            FROM public.accounts
            WHERE id = %s AND account_type = 'School'
            """,
            (school_id,),
        )
        if school is None:
            return None
        students = _rows(
            conn,
            """
            SELECT id, first_name, last_name, student_number, enrollment_status, grade_level
            FROM public.students
            WHERE account_id = %s
            ORDER BY last_name, first_name
            """,
            (school_id,),
        )
        contacts = _rows(
            conn,
            """
            SELECT first_name, last_name, email, phone, title, role
            FROM public.contacts
            WHERE account_id = %s
            ORDER BY is_primary DESC, last_name
            """,
            (school_id,),
        )
        return school, students, contacts

    loaded = _with_conn(read)
    if loaded is None:
        return None
    school, students, contacts = loaded
    enrolled = sum(1 for row in students if row["enrollment_status"] == "Enrolled")
    place = ", ".join(part for part in (school["billing_city"], school["billing_state"], school["billing_country"]) if part)
    return {
        "kind": "school",
        "id": str(school["id"]),
        "eyebrow": "SCHOOL",
        "code": str(school["id"])[:8].upper(),
        "title": school["name"],
        "status": _badge(school["status"]),
        "icon": "grid",
        "updated": _stamp(school["updated_at"]),
        "meta": [
            ("Campus", place or "—", None),
            ("Students", str(len(students)), None),
            ("Phone", school["phone"] or "—", None),
            ("Annual enrollment", str(school["annual_enrollment"] if school["annual_enrollment"] is not None else len(students)), None),
        ],
        "stats": [
            ("Students", str(len(students)), f"{enrolled} enrolled", ""),
            ("Contacts", str(len(contacts)), "People on this school account", ""),
            ("Account type", school["account_type"], "PostgreSQL accounts", ""),
            ("Status", school["status"], "School account", "green-text" if school["status"] == "Active" else ""),
        ],
        "related": [
            _related(
                "Students",
                ["Student", "Number", "Grade", "Status"],
                [
                    [
                        _cell(f"{row['first_name']} {row['last_name']}", f"/admin/students/{row['id']}"),
                        _cell(row["student_number"]),
                        _cell(row["grade_level"]),
                        {"badge": _badge(row["enrollment_status"])},
                    ]
                    for row in students
                ],
            ),
            _related(
                "Contacts",
                ["Name", "Role", "Email", "Phone"],
                [
                    [
                        _cell(f"{row['first_name']} {row['last_name']}"),
                        _cell(row["title"] or row["role"]),
                        _cell(row["email"]),
                        _cell(row["phone"]),
                    ]
                    for row in contacts
                ],
            ),
        ],
        "fields": [
            ("School name", school["name"]),
            ("Status", school["status"]),
            ("Website", school["website"] or "—"),
            ("Phone", school["phone"] or "—"),
            ("City", school["billing_city"] or "—"),
            ("State", school["billing_state"] or "—"),
            ("Country", school["billing_country"] or "—"),
            ("Annual enrollment", str(school["annual_enrollment"] if school["annual_enrollment"] is not None else "—")),
            ("Description", school["description"] or "—"),
            ("Created", _stamp(school["created_at"])),
            ("Last modified", _stamp(school["updated_at"])),
            ("Account type", school["account_type"]),
        ],
        "edit": {
            "action": f"/admin/schools/{school['id']}",
            "fields": [
                {"name": "name", "label": "School name", "value": school["name"]},
                {"name": "website", "label": "Website", "value": school["website"] or ""},
                {"name": "phone", "label": "Phone", "value": school["phone"] or ""},
                {"name": "billing_city", "label": "City", "value": school["billing_city"] or ""},
                {"name": "billing_state", "label": "State", "value": school["billing_state"] or ""},
                {"name": "billing_country", "label": "Country", "value": school["billing_country"] or ""},
                {"name": "status", "label": "Status", "value": school["status"], "options": SCHOOL_STATUSES},
                {"name": "description", "label": "Description", "value": school["description"] or ""},
            ],
        },
        "files": [],
        "chunks": [],
        "chunk_query": "",
        "activity": [
            ("Record updated", "School account saved in PostgreSQL", _stamp(school["updated_at"])),
            ("Record created", school["name"], _stamp(school["created_at"])),
            ("Roster", f"{len(students)} students belong to this school", _stamp(school["updated_at"])),
        ],
        "sources": _sources(0),
    }


def module_record(module_id: str, chunk_query: str = "") -> dict | None:
    if not parse_uuid(module_id):
        return None

    def read(conn):
        module = _one(
            conn,
            """
            SELECT module.id, module.title, module.summary, module.sequence_no, module.created_at,
                   board.code AS board, board.name AS board_name,
                   school_class.grade, subject.name AS subject
            FROM academy.modules AS module
            JOIN academy.offerings AS offering ON offering.id = module.offering_id
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            WHERE module.id = %s
            """,
            (module_id,),
        )
        if module is None:
            return None
        lessons = _rows(
            conn,
            """
            SELECT id, sequence_no, title, summary
            FROM academy.lessons
            WHERE module_id = %s
            ORDER BY sequence_no
            """,
            (module_id,),
        )
        files = _rows(
            conn,
            """
            SELECT lesson_file.kind, lesson_file.file_name, lesson_file.storage_uri,
                   lesson_file.created_at, lesson.title AS lesson_title
            FROM academy.lesson_files AS lesson_file
            JOIN academy.lessons AS lesson ON lesson.id = lesson_file.lesson_id
            WHERE lesson.module_id = %s
            ORDER BY lesson.sequence_no, lesson_file.kind
            """,
            (module_id,),
        )
        progress = _rows(
            conn,
            """
            SELECT progress.id, progress.status, progress.updated_at,
                   student.id AS student_id, student.first_name, student.last_name, student.student_number
            FROM academy.module_progress AS progress
            JOIN academy.enrollments AS enrollment ON enrollment.id = progress.enrollment_id
            JOIN public.students AS student ON student.id = enrollment.student_id
            WHERE progress.module_id = %s
            ORDER BY student.last_name, student.first_name
            """,
            (module_id,),
        )
        assignment = _one(
            conn,
            "SELECT title FROM academy.assignments WHERE module_id = %s",
            (module_id,),
        )
        quiz = _one(
            conn,
            """
            SELECT quiz.title, quiz.pass_mark, COUNT(question.id) AS questions
            FROM academy.quizzes AS quiz
            LEFT JOIN academy.quiz_questions AS question ON question.quiz_id = quiz.id
            WHERE quiz.module_id = %s
            GROUP BY quiz.id
            """,
            (module_id,),
        )
        lab = _one(
            conn,
            "SELECT title, tool_key FROM academy.labs WHERE module_id = %s",
            (module_id,),
        )
        return module, lessons, files, progress, assignment, quiz, lab

    loaded = _with_conn(read)
    if loaded is None:
        return None
    module, lessons, files, progress, assignment, quiz, lab = loaded
    code = f"{module['board']}-{module['grade']}-{module['sequence_no']:03d}"
    query = _clean(chunk_query, 300) or module["title"]
    chunks = search_chunks(query, module_id=str(module["id"]))
    indexed = chunk_count()
    completed = sum(1 for row in progress if row["status"] == "completed")
    assessment = []
    if assignment:
        assessment.append([_cell("Assignment"), _cell(assignment["title"]), _cell("One per module")])
    if quiz:
        assessment.append([_cell("Quiz"), _cell(quiz["title"]), _cell(f"{quiz['questions']} questions · pass {quiz['pass_mark']}")])
    if lab:
        assessment.append([_cell("Lab"), _cell(lab["title"]), _cell(lab["tool_key"])])
    return {
        "kind": "module",
        "id": str(module["id"]),
        "eyebrow": "MODULE",
        "code": code,
        "title": module["title"],
        "status": _badge("Active"),
        "icon": "book",
        "updated": _stamp(module["created_at"]),
        "meta": [
            ("Board", module["board_name"], None),
            ("Class", f"Class {module['grade']}", None),
            ("Subject", module["subject"], None),
            ("Sequence", str(module["sequence_no"]), None),
        ],
        "stats": [
            ("Lessons", str(len(lessons)), "Ordered units in this module", "blue-text"),
            ("Original files", str(len(files)), "Lake storage pointers", ""),
            ("Students in progress", str(len(progress)), f"{completed} completed", ""),
            ("Textbook index", str(indexed if indexed is not None else "—"), f"{len(chunks)} close matches", "green-text" if chunks else ""),
        ],
        "related": [
            _related(
                "Lessons",
                ["Lesson", "Summary"],
                [[_cell(f"{row['sequence_no']}. {row['title']}"), _cell(row["summary"])] for row in lessons],
            ),
            _related(
                "Student progress",
                ["Student", "Number", "Status", "Updated"],
                [
                    [
                        _cell(f"{row['first_name']} {row['last_name']}", f"/admin/students/{row['student_id']}"),
                        _cell(row["student_number"]),
                        {
                            "badge": _badge(row["status"]),
                            "form": _status_form(
                                f"/admin/modules/{module['id']}/progress/{row['id']}",
                                row["status"],
                                PROGRESS_STATUSES,
                            ),
                        },
                        _cell(_stamp(row["updated_at"])),
                    ]
                    for row in progress
                ],
            ),
            _related("Assessment", ["Type", "Title", "Detail"], assessment),
        ],
        "fields": [
            ("Module title", module["title"]),
            ("Module code", code),
            ("Board", f"{module['board']} · {module['board_name']}"),
            ("Class", str(module["grade"])),
            ("Subject", module["subject"]),
            ("Sequence", str(module["sequence_no"])),
            ("Summary", module["summary"] or "—"),
            ("Lessons", str(len(lessons))),
            ("Files", str(len(files))),
            ("Assignment", assignment["title"] if assignment else "—"),
            ("Quiz", quiz["title"] if quiz else "—"),
            ("Created", _stamp(module["created_at"])),
        ],
        "edit": {
            "action": f"/admin/modules/{module['id']}",
            "fields": [
                {"name": "title", "label": "Module title", "value": module["title"]},
                {"name": "summary", "label": "Summary", "value": module["summary"] or ""},
            ],
        },
        "files": [
            _file_row(row["file_name"], f"{row['kind']} · {row['lesson_title']}", row["storage_uri"], row["created_at"])
            for row in files
        ],
        "file_form": {
            "action": f"/admin/modules/{module['id']}/files",
            "lessons": [{"id": str(row["id"]), "title": row["title"]} for row in lessons],
        },
        "chunks": chunks,
        "chunk_query": query,
        "activity": [
            ("Module created", f"{code} · {module['subject']}", _stamp(module["created_at"])),
            ("Lessons", f"{len(lessons)} lessons on this module", _stamp(module["created_at"])),
            ("Original files", f"{len(files)} storage pointers", _stamp(files[0]["created_at"]) if files else "—"),
        ]
        + [
            (
                f"{row['first_name']} {row['last_name']}",
                f"Progress {row['status'].replace('_', ' ')}",
                _stamp(row["updated_at"]),
            )
            for row in progress[:5]
        ],
        "sources": _sources(len(files), len(chunks)),
    }


def _status_form(action: str, value: str, options: tuple[str, ...]) -> dict:
    return {"action": action, "name": "status", "value": value, "options": options}


def _file_row(name: str, detail: str, uri: str, when) -> dict:
    return {"name": name, "detail": detail, "uri": uri, "when": _stamp(when)}


def update_student(student_id: str, form: dict) -> None:
    if not parse_uuid(student_id):
        raise AdminError("Student not found.")
    first_name = _required(form.get("first_name"), 80, "First name")
    last_name = _required(form.get("last_name"), 80, "Last name")
    status = _choice(form.get("enrollment_status"), STUDENT_STATUSES, "Enrollment status")
    school_id = parse_uuid(form.get("account_id"))
    if school_id is None:
        raise AdminError("Choose a school.")

    def write(conn):
        school = _one(
            conn,
            "SELECT id FROM public.accounts WHERE id = %s AND account_type = 'School'",
            (school_id,),
        )
        if school is None:
            raise AdminError("Choose a school account.")
        updated = _one(
            conn,
            """
            UPDATE public.students
            SET first_name = %s, last_name = %s, email = NULLIF(%s, ''), phone = NULLIF(%s, ''),
                grade_level = NULLIF(%s, ''), program_name = NULLIF(%s, ''),
                enrollment_status = %s, account_id = %s, updated_at = now()
            WHERE id = %s
            RETURNING id
            """,
            (
                first_name,
                last_name,
                _clean(form.get("email"), 160),
                _clean(form.get("phone"), 40),
                _clean(form.get("grade_level"), 20),
                _clean(form.get("program_name"), 160),
                status,
                school_id,
                student_id,
            ),
        )
        if updated is None:
            raise AdminError("Student not found.")

    _with_conn(write)


def update_school(school_id: str, form: dict) -> None:
    if not parse_uuid(school_id):
        raise AdminError("School not found.")
    name = _required(form.get("name"), 160, "School name")
    status = _choice(form.get("status"), SCHOOL_STATUSES, "Status")

    def write(conn):
        updated = _one(
            conn,
            """
            UPDATE public.accounts
            SET name = %s, website = NULLIF(%s, ''), phone = NULLIF(%s, ''),
                billing_city = NULLIF(%s, ''), billing_state = NULLIF(%s, ''),
                billing_country = NULLIF(%s, ''), description = NULLIF(%s, ''),
                status = %s, updated_at = now()
            WHERE id = %s AND account_type = 'School'
            RETURNING id
            """,
            (
                name,
                _clean(form.get("website"), 200),
                _clean(form.get("phone"), 40),
                _clean(form.get("billing_city"), 80),
                _clean(form.get("billing_state"), 80),
                _clean(form.get("billing_country"), 80),
                _clean(form.get("description"), 500),
                status,
                school_id,
            ),
        )
        if updated is None:
            raise AdminError("School not found.")

    _with_conn(write)


def update_module(module_id: str, form: dict) -> None:
    if not parse_uuid(module_id):
        raise AdminError("Module not found.")
    title = _required(form.get("title"), 160, "Module title")
    summary = _clean(form.get("summary"), 600)

    def write(conn):
        updated = _one(
            conn,
            "UPDATE academy.modules SET title = %s, summary = %s WHERE id = %s RETURNING id",
            (title, summary, module_id),
        )
        if updated is None:
            raise AdminError("Module not found.")

    _with_conn(write)


def update_progress(progress_id: str, status: str, module_id: str | None = None, student_id: str | None = None) -> None:
    if not parse_uuid(progress_id):
        raise AdminError("Progress row not found.")
    chosen = _choice(status, PROGRESS_STATUSES, "Progress")
    if module_id is not None and parse_uuid(module_id) is None:
        raise AdminError("Module not found.")
    if student_id is not None and parse_uuid(student_id) is None:
        raise AdminError("Student not found.")

    def write(conn):
        filters = ["progress.id = %s"]
        params: list = [chosen, progress_id]
        if module_id:
            filters.append("progress.module_id = %s")
            params.append(module_id)
        if student_id:
            filters.append("enrollment.student_id = %s")
            params.append(student_id)
        row = _one(
            conn,
            f"""
            UPDATE academy.module_progress AS progress
            SET status = %s
            FROM academy.enrollments AS enrollment
            WHERE progress.enrollment_id = enrollment.id
              AND {' AND '.join(filters)}
            RETURNING progress.id
            """,
            tuple(params),
        )
        if row is None:
            raise AdminError("That progress row is not on this record.")

    _with_conn(write)


def update_enrollment(student_id: str, enrollment_id: str, status: str) -> None:
    if not parse_uuid(student_id) or not parse_uuid(enrollment_id):
        raise AdminError("Enrollment not found.")
    chosen = _choice(status, ENROLLMENT_STATUSES, "Enrollment status")

    def write(conn):
        row = _one(
            conn,
            """
            UPDATE academy.enrollments
            SET status = %s
            WHERE id = %s AND student_id = %s
            RETURNING id
            """,
            (chosen, enrollment_id, student_id),
        )
        if row is None:
            raise AdminError("That enrollment is not on this student.")

    _with_conn(write)


def create_student(form: dict) -> str:
    first_name = _required(form.get("first_name"), 80, "First name")
    last_name = _required(form.get("last_name"), 80, "Last name")
    school_id = parse_uuid(form.get("account_id"))
    if school_id is None:
        raise AdminError("Choose a school.")
    status = _choice(form.get("enrollment_status") or "Applicant", STUDENT_STATUSES, "Enrollment status")
    number = f"STU-{uuid.uuid4().hex[:8].upper()}"

    def write(conn):
        school = _one(
            conn,
            "SELECT id FROM public.accounts WHERE id = %s AND account_type = 'School'",
            (school_id,),
        )
        if school is None:
            raise AdminError("Choose a school account.")
        created = _one(
            conn,
            """
            INSERT INTO public.students
                (account_id, first_name, last_name, grade_level, enrollment_status, student_number, start_date)
            VALUES (%s, %s, %s, NULLIF(%s, ''), %s, %s, CURRENT_DATE)
            RETURNING id
            """,
            (school_id, first_name, last_name, _clean(form.get("grade_level"), 20), status, number),
        )
        return str(created["id"])

    return _with_conn(write)


def create_school(form: dict) -> str:
    name = _required(form.get("name"), 160, "School name")

    def write(conn):
        created = _one(
            conn,
            """
            INSERT INTO public.accounts (name, account_type, phone, billing_city, billing_state, status)
            VALUES (%s, 'School', NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''), 'Active')
            RETURNING id
            """,
            (name, _clean(form.get("phone"), 40), _clean(form.get("billing_city"), 80), _clean(form.get("billing_state"), 80)),
        )
        return str(created["id"])

    return _with_conn(write)


def create_module(form: dict) -> str:
    offering_id = parse_uuid(form.get("offering_id"))
    if offering_id is None:
        raise AdminError("Choose a class and subject.")
    title = _required(form.get("title"), 160, "Module title")
    summary = _clean(form.get("summary"), 600)

    def write(conn):
        offering = _one(conn, "SELECT id FROM academy.offerings WHERE id = %s", (offering_id,))
        if offering is None:
            raise AdminError("That class and subject was not found.")
        sequence = _one(
            conn,
            "SELECT COALESCE(MAX(sequence_no), 0) + 1 AS n FROM academy.modules WHERE offering_id = %s",
            (offering_id,),
        )["n"]
        module = _one(
            conn,
            """
            INSERT INTO academy.modules (offering_id, sequence_no, title, summary)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (offering_id, sequence, title, summary),
        )
        module_id = module["id"]
        _one(
            conn,
            """
            INSERT INTO academy.lessons (module_id, sequence_no, title, summary)
            VALUES (%s, 1, %s, %s)
            RETURNING id
            """,
            (module_id, title, summary),
        )
        _one(
            conn,
            "INSERT INTO academy.assignments (module_id, title, instructions) VALUES (%s, %s, %s) RETURNING id",
            (module_id, f"{title} assignment", "Complete the tasks for this module."),
        )
        _one(
            conn,
            "INSERT INTO academy.quizzes (module_id, title, pass_mark) VALUES (%s, %s, 40) RETURNING id",
            (module_id, f"{title} quiz"),
        )
        _one(
            conn,
            """
            INSERT INTO academy.labs (module_id, title, tool_key, instructions)
            VALUES (%s, %s, 'python', 'Complete the lab activity for this module.')
            RETURNING id
            """,
            (module_id, f"{title} lab"),
        )
        return str(module_id)

    return _with_conn(write)


def add_lesson_file(module_id: str, form: dict) -> None:
    if not parse_uuid(module_id):
        raise AdminError("Module not found.")
    lesson_id = parse_uuid(form.get("lesson_id"))
    if lesson_id is None:
        raise AdminError("Choose a lesson.")
    kind = _choice(form.get("kind"), FILE_KINDS, "File kind")
    file_name = _required(form.get("file_name"), 120, "File name")
    if "/" in file_name or "\\" in file_name:
        raise AdminError("File name cannot include a path.")
    storage_uri = _clean(form.get("storage_uri"), 400)
    if not storage_uri.startswith("lake://"):
        raise AdminError("Storage URI must start with lake://.")

    def write(conn):
        lesson = _one(
            conn,
            "SELECT id FROM academy.lessons WHERE id = %s AND module_id = %s",
            (lesson_id, module_id),
        )
        if lesson is None:
            raise AdminError("That lesson is not on this module.")
        _one(
            conn,
            """
            INSERT INTO academy.lesson_files (lesson_id, kind, file_name, content_type, storage_uri)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (lesson_id, kind, file_name, _FILE_TYPES[kind], storage_uri),
        )

    _with_conn(write)


_LISTS = {
    "teachers": (
        "Teachers",
        "Faculty profiles linked to students and classes",
        "users",
        """
        SELECT id::text AS id, first_name || ' ' || last_name AS title, teacher_number AS code,
               status, email AS owner, updated_at
        FROM public.teachers
        WHERE (%s = '' OR first_name ILIKE %s OR last_name ILIKE %s OR COALESCE(email, '') ILIKE %s)
        ORDER BY last_name, first_name
        LIMIT 100
        """,
    ),
    "classes": (
        "Class Sections",
        "Board classes used by curriculum offerings",
        "book",
        """
        SELECT school_class.id::text AS id, school_class.name AS title,
               board.code || '-' || school_class.grade AS code, 'Active' AS status,
               board.name AS owner, school_class.created_at AS updated_at
        FROM academy.classes AS school_class
        JOIN academy.boards AS board ON board.id = school_class.board_id
        WHERE (%s = '' OR school_class.name ILIKE %s OR board.code ILIKE %s OR board.name ILIKE %s)
        ORDER BY board.code, school_class.grade
        LIMIT 100
        """,
    ),
    "enrollments": (
        "Enrollments",
        "Student enrollment in a class and subject",
        "users",
        """
        SELECT enrollment.id::text AS id,
               student.first_name || ' ' || student.last_name AS title,
               board.code || ' ' || school_class.grade AS code,
               enrollment.status, subject.name AS owner, enrollment.created_at AS updated_at,
               student.id AS student_id
        FROM academy.enrollments AS enrollment
        JOIN public.students AS student ON student.id = enrollment.student_id
        JOIN academy.offerings AS offering ON offering.id = enrollment.offering_id
        JOIN academy.classes AS school_class ON school_class.id = offering.class_id
        JOIN academy.boards AS board ON board.id = school_class.board_id
        JOIN academy.subjects AS subject ON subject.id = offering.subject_id
        WHERE (%s = '' OR student.first_name ILIKE %s OR student.last_name ILIKE %s OR subject.name ILIKE %s)
        ORDER BY enrollment.created_at DESC
        LIMIT 100
        """,
    ),
    "boards": (
        "Boards & Grades",
        "Education boards and the classes under each board",
        "book",
        """
        SELECT board.id::text AS id, board.name AS title, board.code,
               'Active' AS status,
               (SELECT COUNT(*) FROM academy.classes school_class WHERE school_class.board_id = board.id)::text AS owner,
               board.created_at AS updated_at
        FROM academy.boards AS board
        WHERE (%s = '' OR board.name ILIKE %s OR board.code ILIKE %s OR board.name ILIKE %s)
        ORDER BY board.code
        """,
    ),
    "subjects": (
        "Subjects",
        "Subject catalog used by curriculum offerings",
        "book",
        """
        SELECT subject.id::text AS id, subject.name AS title, subject.code,
               'Active' AS status,
               (SELECT COUNT(*) FROM academy.offerings offering WHERE offering.subject_id = subject.id)::text AS owner,
               subject.created_at AS updated_at
        FROM academy.subjects AS subject
        WHERE (%s = '' OR subject.name ILIKE %s OR subject.code ILIKE %s OR subject.name ILIKE %s)
        ORDER BY subject.name
        """,
    ),
    "files": (
        "Knowledge Sources",
        "Video, presentation, and note files stored for lessons",
        "file",
        """
        SELECT lesson_file.id::text AS id, lesson_file.file_name AS title, lesson_file.kind AS code,
               'Active' AS status, module.title AS owner, lesson_file.created_at AS updated_at,
               module.id AS module_id
        FROM academy.lesson_files AS lesson_file
        JOIN academy.lessons AS lesson ON lesson.id = lesson_file.lesson_id
        JOIN academy.modules AS module ON module.id = lesson.module_id
        WHERE (%s = '' OR lesson_file.file_name ILIKE %s OR module.title ILIKE %s OR lesson_file.kind ILIKE %s)
        ORDER BY lesson_file.created_at DESC
        LIMIT 100
        """,
    ),
    "documents": (
        "Document Versions",
        "Stored document metadata linked to portal records",
        "file",
        """
        SELECT id::text, file_name AS title, related_type AS code,
               COALESCE(classification, 'Active') AS status, lake_uri AS owner, created_at AS updated_at
        FROM public.documents
        WHERE (%s = '' OR file_name ILIKE %s OR related_type ILIKE %s OR COALESCE(classification, '') ILIKE %s)
        ORDER BY created_at DESC
        LIMIT 100
        """,
    ),
    "progress": (
        "Lesson Completion",
        "Module progress for each enrollment",
        "chart",
        """
        SELECT progress.id::text AS id, module.title, student.student_number AS code, progress.status,
               student.first_name || ' ' || student.last_name AS owner, progress.updated_at,
               module.id AS module_id
        FROM academy.module_progress AS progress
        JOIN academy.enrollments AS enrollment ON enrollment.id = progress.enrollment_id
        JOIN public.students AS student ON student.id = enrollment.student_id
        JOIN academy.modules AS module ON module.id = progress.module_id
        WHERE (%s = '' OR module.title ILIKE %s OR student.first_name ILIKE %s OR student.last_name ILIKE %s)
        ORDER BY progress.updated_at DESC
        LIMIT 100
        """,
    ),
    "submissions": (
        "Assignment Submissions",
        "Work issued when a module is completed",
        "chart",
        """
        SELECT submission.id::text AS id, assignment.title, student.student_number AS code, submission.status,
               student.first_name || ' ' || student.last_name AS owner, submission.created_at AS updated_at,
               student.id AS student_id
        FROM academy.assignment_submissions AS submission
        JOIN academy.assignments AS assignment ON assignment.id = submission.assignment_id
        JOIN academy.enrollments AS enrollment ON enrollment.id = submission.enrollment_id
        JOIN public.students AS student ON student.id = enrollment.student_id
        WHERE (%s = '' OR assignment.title ILIKE %s OR student.first_name ILIKE %s OR student.last_name ILIKE %s)
        ORDER BY submission.created_at DESC
        LIMIT 100
        """,
    ),
    "attempts": (
        "Quiz Attempts",
        "Quiz scores recorded for an enrollment",
        "chart",
        """
        SELECT attempt.id::text AS id, quiz.title, COALESCE(attempt.score::text, '—') AS code,
               'completed' AS status, student.first_name || ' ' || student.last_name AS owner,
               attempt.created_at AS updated_at, student.id AS student_id
        FROM academy.quiz_attempts AS attempt
        JOIN academy.quizzes AS quiz ON quiz.id = attempt.quiz_id
        JOIN academy.enrollments AS enrollment ON enrollment.id = attempt.enrollment_id
        JOIN public.students AS student ON student.id = enrollment.student_id
        WHERE (%s = '' OR quiz.title ILIKE %s OR student.first_name ILIKE %s OR student.last_name ILIKE %s)
        ORDER BY attempt.created_at DESC
        LIMIT 100
        """,
    ),
    "prompts": (
        "Prompt Versions",
        "Saved tutor prompts from the portal",
        "spark",
        """
        SELECT id::text, title, topic AS code, 'Active' AS status, topic AS owner, NULL::timestamptz AS updated_at
        FROM prompts
        WHERE (%s = '' OR title ILIKE %s OR topic ILIKE %s OR body ILIKE %s)
        ORDER BY id DESC
        LIMIT 100
        """,
    ),
}


def knowledge_catalog() -> dict:
    def read(conn):
        return _rows(
            conn,
            """
            SELECT board.id::text AS board_id, board.code AS board_code, board.name AS board_name,
                   school_class.id::text AS class_id, school_class.name AS class_name, school_class.grade,
                   module.id::text AS module_id, module.title AS module_title, subject.name AS subject
            FROM academy.modules AS module
            JOIN academy.offerings AS offering ON offering.id = module.offering_id
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            ORDER BY board.code, school_class.grade, subject.name, module.sequence_no, module.title
            """,
        )

    boards: dict[str, dict] = {}
    classes: dict[str, dict] = {}
    modules = []
    for row in _with_conn(read):
        boards[row["board_id"]] = {
            "id": row["board_id"],
            "code": row["board_code"],
            "name": row["board_name"],
        }
        classes[row["class_id"]] = {
            "id": row["class_id"],
            "board_id": row["board_id"],
            "name": row["class_name"],
            "grade": row["grade"],
        }
        modules.append(
            {
                "id": row["module_id"],
                "class_id": row["class_id"],
                "board_id": row["board_id"],
                "title": row["module_title"],
                "subject": row["subject"],
            }
        )
    return {"boards": list(boards.values()), "classes": list(classes.values()), "modules": modules}


def knowledge_target(board_id: str, class_id: str, module_id: str) -> dict:
    board = parse_uuid(board_id)
    school_class = parse_uuid(class_id)
    module = parse_uuid(module_id)
    if not board or not school_class or not module:
        raise AdminError("Choose a board, class, and module.")

    def read(conn):
        return _one(
            conn,
            """
            SELECT board.id::text AS board_id, board.code AS board_code, board.name AS board_name,
                   school_class.id::text AS class_id, school_class.name AS class_name, school_class.grade,
                   module.id::text AS module_id, module.title AS module_title, subject.name AS subject
            FROM academy.modules AS module
            JOIN academy.offerings AS offering ON offering.id = module.offering_id
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            WHERE board.id = %s AND school_class.id = %s AND module.id = %s
            """,
            (board, school_class, module),
        )

    row = _with_conn(read)
    if row is None:
        raise AdminError("Choose a board, class, and module that belong together.")
    return {
        "board_id": row["board_id"],
        "board_code": row["board_code"],
        "board_name": row["board_name"],
        "class_id": row["class_id"],
        "class_name": row["class_name"],
        "grade": row["grade"],
        "module_id": row["module_id"],
        "module_title": row["module_title"],
        "subject": row["subject"],
    }


def simple_list(kind: str, query: str = "") -> dict | None:
    spec = _LISTS.get(kind)
    if spec is None:
        return None
    name, description, icon, sql = spec
    text = _clean(query, 80)
    like = f"%{text}%"
    rows = _with_conn(lambda conn: _rows(conn, sql, (text, like, like, like)))
    listed = []
    for row in rows:
        href = None
        if row.get("module_id"):
            href = f"/admin/modules/{row['module_id']}"
        elif row.get("student_id"):
            href = f"/admin/students/{row['student_id']}"
        listed.append(
            {
                "href": href,
                "title": row["title"],
                "code": row.get("code") or "—",
                "status": _badge(row.get("status") or "Active"),
                "owner": row.get("owner") or "—",
                "modified": _stamp(row.get("updated_at")),
            }
        )
    return {
        "slug": kind,
        "name": name,
        "description": description,
        "icon": icon,
        "query": text,
        "total": len(listed),
        "shown": len(listed),
        "rows": listed,
    }


def curriculum_page() -> dict:
    def read(conn):
        boards = _rows(
            conn,
            """
            SELECT board.code, board.name,
                   COUNT(DISTINCT school_class.id) AS classes,
                   COUNT(DISTINCT module.id) AS modules
            FROM academy.boards AS board
            LEFT JOIN academy.classes AS school_class ON school_class.board_id = board.id
            LEFT JOIN academy.offerings AS offering ON offering.class_id = school_class.id
            LEFT JOIN academy.modules AS module ON module.offering_id = offering.id
            GROUP BY board.id
            ORDER BY board.code
            """,
        )
        subjects = _rows(
            conn,
            """
            SELECT subject.name, COUNT(module.id) AS modules
            FROM academy.subjects AS subject
            LEFT JOIN academy.offerings AS offering ON offering.subject_id = subject.id
            LEFT JOIN academy.modules AS module ON module.offering_id = offering.id
            GROUP BY subject.id
            ORDER BY subject.name
            """,
        )
        versions = _rows(
            conn,
            """
            SELECT board.code AS board, school_class.grade, subject.name AS subject,
                   COUNT(DISTINCT module.id) AS modules
            FROM academy.offerings AS offering
            JOIN academy.classes AS school_class ON school_class.id = offering.class_id
            JOIN academy.boards AS board ON board.id = school_class.board_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            LEFT JOIN academy.modules AS module ON module.offering_id = offering.id
            GROUP BY board.code, school_class.grade, subject.name
            HAVING COUNT(module.id) > 0
            ORDER BY board.code, school_class.grade, subject.name
            LIMIT 12
            """,
        )
        modules = _rows(
            conn,
            """
            SELECT module.id, module.title, subject.name AS subject,
                   COUNT(DISTINCT lesson.id) AS lessons,
                   COUNT(DISTINCT lesson_file.id) AS files
            FROM academy.modules AS module
            JOIN academy.offerings AS offering ON offering.id = module.offering_id
            JOIN academy.subjects AS subject ON subject.id = offering.subject_id
            LEFT JOIN academy.lessons AS lesson ON lesson.module_id = module.id
            LEFT JOIN academy.lesson_files AS lesson_file ON lesson_file.lesson_id = lesson.id
            GROUP BY module.id, subject.name
            ORDER BY COUNT(DISTINCT lesson_file.id) DESC, module.title
            LIMIT 8
            """,
        )
        return boards, subjects, versions, modules

    boards, subjects, versions, modules = _with_conn(read)
    published = sum(row["modules"] for row in versions)
    return {
        "boards": [dict(row) for row in boards],
        "subjects": [dict(row) for row in subjects],
        "versions": [dict(row) for row in versions],
        "modules": [
            {
                "id": str(row["id"]),
                "title": row["title"],
                "subject": row["subject"],
                "lessons": row["lessons"],
                "files": row["files"],
            }
            for row in modules
        ],
        "module_total": sum(row["modules"] for row in boards),
        "subject_total": len(subjects),
        "published": published,
    }
