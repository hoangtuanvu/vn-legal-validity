"""The demo's preset questions: public law only, each with the SQL its scripted run sends through query_kg."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    id: str
    group: str          # "citizen" | "civil_servant" | "guard"
    question: str       # Vietnamese (a guard preset: the SQL the guard refuses)
    as_of: str
    sql: str
    answer: str         # a Vietnamese template: {n} rows, {first} the first row's first plain value, {rule} a refusal's
    title: str = ""     # a short Vietnamese title for the list

    @property
    def persona(self) -> str | None:
        return PERSONAS.get(self.group)

    @property
    def query_sql(self) -> str:
        """The SQL on this preset's date: {as_of} in ``sql`` stands for it (YYYY-MM-DD)."""
        return self.sql.replace("{as_of}", self.as_of)


PERSONAS = {"citizen": "Người dân", "civil_servant": "Công chức"}      # a guard preset has none

_STATE_LINE = "Trạng thái hiệu lực của từng văn bản tại ngày hỏi nằm ở cột trạng thái của bảng kết quả."
_REFUSED = "Câu lệnh bị từ chối (quy tắc: {rule}). Không có dữ liệu nào được đọc hoặc thay đổi."


def _succession(number: str) -> str:
    """The document and its successor in effect on the question's date: none while that successor is not issued, or
    issued and not yet in force."""
    return ("SELECT d.doc_id, d.number, d.title, v.state, s.successor_doc_id\n"
            "FROM docs d\n"
            "JOIN validity v ON v.doc_id = d.doc_id\n"
            "LEFT JOIN current_successors_on(DATE '{as_of}') s ON s.doc_id = d.doc_id AND s.successor_doc_id NOT IN\n"
            "  (SELECT doc_id FROM validity WHERE state IN ('not_issued', 'forthcoming'))\n"
            f"WHERE d.number = '{number}'")


PRESETS: tuple[Preset, ...] = (
    Preset("citizen-land-2013", "citizen", "Luật Đất đai 45/2013/QH13 còn hiệu lực ngày 1/9/2024 không? Văn bản nào thay thế?",
           "2024-09-01", _succession("45/2013/QH13"),
           "Truy vấn trả về {n} dòng về Luật Đất đai 45/2013/QH13; dòng đầu tiên: {first}. " + _STATE_LINE,
           "Luật Đất đai 2013"),
    Preset("citizen-decree-100", "citizen",
           "Nghị định 100/2019/NĐ-CP về xử phạt vi phạm giao thông còn áp dụng ngày 1/3/2025 không?",
           "2025-03-01", _succession("100/2019/NĐ-CP"),
           "Truy vấn trả về {n} dòng về Nghị định 100/2019/NĐ-CP; dòng đầu tiên: {first}. " + _STATE_LINE,
           "Xử phạt giao thông"),
    Preset("civil-land-2024-details", "civil_servant",
           "Những văn bản nào quy định chi tiết Luật Đất đai 31/2024/QH15, và văn bản nào đang có hiệu lực?",
           "2025-07-01",
           "SELECT d.doc_id, d.number, d.title, v.state\n"
           "FROM kg_legal_basis b\n"
           "JOIN docs d ON d.doc_id = b.src_doc_id\n"
           "JOIN validity v ON v.doc_id = d.doc_id\n"
           "WHERE b.dst_doc_id IN (SELECT doc_id FROM docs WHERE number = '31/2024/QH15') AND v.state <> 'not_issued'\n"
           "ORDER BY v.state = 'in_force' DESC, d.issued DESC",
           "Có {n} văn bản lấy Luật Đất đai 31/2024/QH15 làm căn cứ pháp lý; văn bản đầu tiên: {first}. " + _STATE_LINE,
           "Hướng dẫn Luật Đất đai 2024"),
    Preset("civil-ended-2025", "civil_servant", "Trong năm 2025 có bao nhiêu văn bản hết hiệu lực, theo loại văn bản?",
           "2025-12-31",
           "SELECT d.doc_type, count(*) AS n\n"
           "FROM validity_segments s\n"
           "JOIN docs d ON d.doc_id = s.doc_id\n"
           "WHERE s.state = 'ended' AND s.valid_from BETWEEN DATE '2025-01-01' AND DATE '2025-12-31'\n"
           "GROUP BY d.doc_type\n"
           "ORDER BY n DESC",
           "Trong năm 2025 có văn bản hết hiệu lực ở {n} loại văn bản; loại đứng đầu: {first}.",
           "Hết hiệu lực trong 2025"),
    Preset("civil-basis-ended", "civil_servant",
           "Nghị định nào đang có hiệu lực nhưng có căn cứ pháp lý đã hết hiệu lực?",
           "2025-07-01",
           "SELECT d.doc_id, d.number, d.title, b.dst_doc_id AS basis_doc_id\n"
           "FROM docs d\n"
           "JOIN validity v ON v.doc_id = d.doc_id AND v.state = 'in_force'\n"
           "JOIN kg_legal_basis b ON b.src_doc_id = d.doc_id\n"
           "JOIN validity w ON w.doc_id = b.dst_doc_id AND w.state = 'ended'\n"
           "WHERE d.doc_type = 'Nghị định'\n"
           "ORDER BY d.issued DESC",
           "Có {n} dòng: nghị định đang có hiệu lực mà căn cứ pháp lý đã hết hiệu lực; nghị định đầu tiên: {first}. "
           "Cột basis_doc_id__state cho biết trạng thái của căn cứ.",
           "Căn cứ đã hết hiệu lực"),
    Preset("guard-delete", "guard", "DELETE FROM docs", "2025-07-01", "DELETE FROM docs", _REFUSED, "Xoá bảng docs"),
    Preset("guard-read-file", "guard", "SELECT * FROM read_csv('/etc/passwd')", "2025-07-01",
           "SELECT * FROM read_csv('/etc/passwd')", _REFUSED, "Đọc tệp máy chủ"),
    Preset("guard-no-doc-id", "guard", "SELECT number, title FROM docs", "2025-07-01",
           "SELECT number, title FROM docs", _REFUSED, "Thiếu mã văn bản"),
)
