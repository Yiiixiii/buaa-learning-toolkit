"""Exercise isolated entry, source accounting, imposition and physical print destinations."""
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from pypdf import PdfReader
import pytest
from reportlab.pdfgen.canvas import Canvas

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[1]
API = runpy.run_path(str(SKILL/"scripts/exam.py"))


def sample(tmp_path):
    shutil.copytree(SKILL/"assets", tmp_path/"materials")
    return API["read"](tmp_path/"materials/plan.json"), tmp_path/"materials"


def test_offline_entry(tmp_path):
    result = json.loads(subprocess.check_output([
        sys.executable, "-I", "-B", str(ROOT/"start.py"), "--exam", "--course-dir", str(tmp_path)
    ], cwd=tmp_path, encoding="utf-8"))
    assert result["status"] == "package_ok" and result["mode"] == "exam"
    assert all(Path(p).is_file() for p in [*result["read"], result["workflow"], result["build_guide"], result["script"]])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("problem", ["unit", "task", "star", "clue", "duplicate", "path", "quote", "orphan"])
def test_invalid(tmp_path, problem):
    data, base = sample(tmp_path)
    first, second = data["volumes"][0]["sections"]
    if problem == "unit":
        data["sources"][0]["units"].append("新讲解")
    if problem == "task":
        data["tasks"]["作业2"] = "notes:作业1"
    if problem == "star":
        second["star"] = True
    if problem == "clue":
        second["clues"][0].pop()
    if problem == "duplicate":
        second["example"]["tasks"].append("作业1")
    if problem == "path":
        shutil.copy(base/"course.txt", tmp_path)
        data["sources"][0]["file"] = "../course.txt"
    if problem == "quote":
        first["exam"]["quote"] = "必须考"
    if problem == "orphan":
        second["example"]["tasks"].append("未登记")
    with pytest.raises(ValueError):
        API["audit"](data, base)


def test_pdf_sources_and_six_up(tmp_path):
    data, base = sample(tmp_path)
    src = base/"slides.pdf"
    c = Canvas(str(src), pagesize=(720, 405))
    for i in range(7):
        c.drawString(30, 200, f"Slide-{i+1}")
        c.showPage()
    c.save()
    data["sources"].append({"id": "file", "kind": "课件", "file": src.name})
    data["volumes"][0]["sections"][0]["refs"].extend(f"file:{i}" for i in range(1, 7))
    with pytest.raises(ValueError, match="file:7"):
        API["audit"](data, base)
    data["excluded"] = {"file:7": "封底"}
    API["audit"](data, base)
    API["six_up"](src, tmp_path/"handout.pdf")
    a, b = PdfReader(tmp_path/"handout.pdf").pages
    assert all(f"Slide-{i}" in a.extract_text() for i in range(1, 7))
    assert "Slide-7" in b.extract_text() and "Slide-7" not in a.extract_text()


def test_earlier_snapshot(tmp_path):
    data, base = sample(tmp_path)
    _, _, hashes = API["inventory"](data, base)
    API["save"](tmp_path/"review.json", {"snapshot": {"sources": hashes}})
    result = API["changes"](data, base, tmp_path)
    assert result["notice"] and not result["changed_sources"]
    assert result["review_sections"] == ["code", "example", "variance"]


def test_latex():
    assert API["formula"](r"w=20\%")
    with pytest.raises(ValueError):
        API["formula"](r"w=20%")
    assert API["formula"](r"\begin{pmatrix}1&2\\3&4\end{pmatrix}")
    for value in [r"\input{local}", r"\csname input\endcsname", r"\write18{x}", r"\^^69nput"]:
        with pytest.raises(ValueError):
            API["formula"](value)


@pytest.mark.skipif(not (shutil.which("xelatex") and shutil.which("pdftoppm") and shutil.which("pdftotext")), reason="print toolchain")
def test_print_and_reflow(tmp_path):
    data, base = sample(tmp_path)
    data["volumes"][0]["sections"][0]["loc"] = "PPT p4 · 19–21"
    initial = tmp_path/"v1"
    API["build"](data, base, initial)
    assert sorted(x.name for x in (initial/"print").glob("*.pdf")) == ["L02.pdf", "T01.pdf"]
    first = PdfReader(initial/"print/T01.pdf")
    assert len(first.outline[-1]) == 1
    assert "例1" not in "".join(first.pages[0].extract_text().split())
    assert "例1：" in "".join(first.pages[2].extract_text().split())
    assert first.page_labels == ["1", "索引1", "2"]
    assert [o.title for o in first.outline[:2]] == ["本章目录", "题干索引"]
    assert ["PPT" in pg.extract_text() for pg in first.pages] == [False, False, True]
    position = API["read"](initial/"positions.json")["example"]
    assert position["number"] == "1.1" and position["end_page"] == 2
    assert position["page"] == 2 and position["pdf_page"] == 3
    task = API["read"](initial/"coverage.json")["tasks"]["作业1"]
    assert task["solution"] == position and task["related"][0]["anchor"] == "T01.001"
    with pytest.raises(ValueError):
        API["verify"](data, base, initial)
    with pytest.raises(FileExistsError):
        API["build"](data, base, initial)
    data["volumes"][0]["sections"][0]["blocks"] += [{"text": "追加来源说明。"}]*75
    data["global_index"] = True
    assert API["changes"](data, base, initial)["review_sections"] == ["variance"]
    out = tmp_path/"v2"
    API["build"](data, base, out)
    page = API["read"](out/"positions.json")["example"]["page"]
    assert page > 2
    end = API["read"](out/"positions.json")["variance"]["end_page"]
    assert end > 2
    assert f"p2–{end}" in "".join(PdfReader(out/"print/T01.pdf").pages[1].extract_text().split())
    toc = "".join("".join(p.extract_text().split()) for p in PdfReader(out/"print/00.pdf").pages)
    assert f"T01/{page}(T01.002)" in toc
    record = API["read"](out/"review.json")
    record["decision"] = "pass"
    record["checks"] = dict.fromkeys(record["checks"], "fixture")
    record["pages"] = {k: ["fixture"]*len(v) for k, v in record["pages"].items()}
    fields = ("slide_wording", "lecture_explanations", "topic_integration")
    assert record["source_review"] == {code: dict.fromkeys(fields, "") for code in ("T01", "L02")}
    dest = tmp_path/"ready"
    for code in ("T01", "L02"):
        for key in fields:
            API["save"](out/"review.json", record)
            with pytest.raises(ValueError, match=f"source_review.{code}.{key}"):
                API["publish"](data, base, out, dest)
            assert not dest.exists()
            record["source_review"][code][key] = "fixture"
    API["save"](out/"review.json", record)
    API["publish"](data, base, out, dest)
    assert sorted(x.name for x in dest.iterdir()) == sorted(record["pages"])
    with pytest.raises(FileExistsError):
        API["publish"](data, base, out, dest)
    assert not API["changes"](data, base, out)["changed_sources"]
    source = base/"lecture.txt"
    old = source.read_bytes()
    source.write_bytes(old + b"\n")
    assert API["changes"](data, base, out) == {"changed_sources": ["talk"], "review_sections": ["variance"]}
    with pytest.raises(ValueError, match="变化"):
        API["verify"](data, base, out)
    source.write_bytes(old)
    with (out/"print/T01.pdf").open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(ValueError, match="变化"):
        API["verify"](data, base, out)


@pytest.mark.parametrize("key", ["fill_blanks", "written_answers", "calculations"])
@pytest.mark.parametrize("value", [None, "  ", False])
def test_each_question_type_needs_review(tmp_path, monkeypatch, key, value):
    data = {"volumes": [{"kind": "理论"}]}
    snapshot = {"pdfs": {"T01.pdf": {"pages": 1}}}
    monkeypatch.setitem(API["verify"].__globals__, "proof", lambda *_: snapshot)
    checks = dict.fromkeys(API["CHECKS"], "fixture")
    assert key in checks
    if value is None:
        del checks[key]
    else:
        checks[key] = value
    record = {"snapshot": snapshot, "pages": {"T01.pdf": ["fixture"]},
              "checks": checks, "decision": "pass"}
    API["save"](tmp_path/"review.json", record)
    with pytest.raises(ValueError, match=key):
        API["verify"](data, tmp_path, tmp_path)


def test_related_scope(tmp_path):
    data, base = sample(tmp_path)
    for invalid in (["code"], ["missing"], ["variance"], ["example", "example"]):
        data["volumes"][0]["sections"][0]["related"] = invalid
        with pytest.raises(ValueError, match="关联小节"):
            API["audit"](data, base)


@pytest.mark.skipif(not all(shutil.which(k) for k in ("xelatex", "pdftoppm", "pdftotext")), reason="print toolchain")
def test_long_sections(tmp_path):
    data, base = sample(tmp_path)
    sections = data["volumes"][0]["sections"]
    sections.extend(dict(id=f"x{i}", level=i % 3 + 1, title=f"方法比较与适用范围 {i}", refs=["notes:定义"],
                         terms=["比较"], clues=[["已知若干观测值", "求差异", "比较测量条件"]],
                         blocks=[{"text": "对比单位和样本量。"}]) for i in range(130))
    dest = tmp_path/"pack"
    dest.mkdir()
    sources, _ = API["audit"](data, base)
    data["volumes"] = data["volumes"][:1]
    positions = API["volumes"](data, sources, tmp_path, dest)
    pdf = PdfReader(dest/"T01.pdf")
    first = positions["variance"]
    assert first["page"] >= 3 and first["pdf_page"] - first["page"] >= 2
    assert positions["x129"]["page"] > first["page"]
    for pos in positions.values():
        assert pdf.page_labels[pos["pdf_page"]-1] == str(pos["page"])


@pytest.mark.parametrize("levels", [(0, 1), (1, 3), (1, 4), (2, 1), (True, 1), (1, "2")])
def test_heading_levels(tmp_path, levels):
    data, base = sample(tmp_path)
    for sec, level in zip(data["volumes"][0]["sections"], levels):
        sec["level"] = level
    with pytest.raises(ValueError, match="标题层级"):
        API["audit"](data, base)


def test_shared_contents_and_steps(tmp_path):
    data, base = sample(tmp_path)
    rows = API["contents_rows"]([(3, "T01.003", "字段与单位", "12")])
    assert rows == [r"\begin{KitContents}", r"\KitRow{3}{T01.003}{字段与单位}{12}", r"\end{KitContents}"]
    assert API["block"]({"text": "2. 代入。"}, {}, tmp_path).startswith(r"\KitStep{2}")
    assert API["block"]({"text": "2.5 是均值。"}, {}, tmp_path).startswith("2.5")
    assert API["block"]({"keyword": "判据。"}, {}, tmp_path).endswith(r"判据：}\par\nopagebreak")
    for sec in data["volumes"][0]["sections"]:
        sec.pop("level", None)
    API["audit"](data, base)


def test_contents_checks_title_order_and_page():
    rows = [("T01.001", "总量", 3), ("T01.002", "比较", 11)]
    raw = "T01.001总量...3T01.002比较....11"
    API["check_contents"](raw, rows)
    for altered in (raw.replace("总量", "均值"), raw.replace("...3", "...30"), raw[:-1]):
        with pytest.raises(ValueError, match="目录标题或页码"):
            API["check_contents"](altered, rows)
    with pytest.raises(ValueError, match="目录标题或页码"):
        API["check_contents"](raw, rows[::-1])


@pytest.mark.skipif(not all(shutil.which(k) for k in ("xelatex", "pdftotext")), reason="print toolchain")
def test_figure_and_reading_cue_stay_on_one_page(tmp_path):
    from PIL import Image

    source = tmp_path/"curve.png"
    Image.new("L", (600, 360), color=200).save(source)
    figure = API["block"]({"image": {"id": "curve", "caption": "Curve A: peak at 12."}},
                          {"curve": ({"id": "curve"}, source)}, tmp_path)
    dest = tmp_path/"print"
    dest.mkdir()
    data = {"course": "Data", "edition": "1"}
    pages = API["compile_pdf"](tmp_path, dest, data, "T01", "Signals",
                               [r"Start\par\vspace{.77\textheight}", figure])
    pdf = PdfReader(dest/"T01.pdf")
    assert len(pages) == 2 and "CurveA:" in pages[1]
    assert len(pdf.pages[1].images) == 1


def test_grouped_clue_locations(tmp_path):
    data, base = sample(tmp_path)
    a, b = data["volumes"][0]["sections"]
    a.update(loc="PPT p4 · 19–21", index_role="定义")
    lines = API["front_matter"]([("T01.001", a, "* 样本方差"),
                                 ("T01.002", dict(b, number=a["number"]), "例1（作业1）三次测量的样本方差")], "测量")
    tex = "\n".join(lines)
    assert tex.count(r"\begin{KitClues}") == 1 and a["loc"] not in tex
    assert r"\KitLocation{定义}{T01.001}{1.1}" in tex
    assert r"\KitLocation{例1}{T01.002}{1.1}" in tex
    assert r"\ensuremath{\rightarrow}" in tex
    b["number"] = a["number"]
    with pytest.raises(ValueError, match="小节编号"):
        API["audit"](data, base)


def test_text_example(tmp_path, monkeypatch):
    data, base = sample(tmp_path)
    ex = data["volumes"][0]["sections"][1]["example"]
    ex.pop("goal")
    ex.pop("given")
    with pytest.raises(KeyError):
        API["audit"](data, base)
    ex.update(kind="文字", question="为什么自由度少一？", answer="离差之和等于零。")
    sources, _ = API["audit"](data, base)
    lines = []

    def capture(*args):
        lines.extend(args[-1])
        raise StopIteration

    monkeypatch.setitem(API["volumes"].__globals__, "compile_pdf", capture)
    with pytest.raises(StopIteration):
        API["volumes"](data, sources, tmp_path, tmp_path)
    i = next(i for i, line in enumerate(lines) if ex["question"] in line)
    assert r"\leavevmode\label{T01.002}\textbf{例1：}" + ex["question"] in lines[i]
    assert lines[i + 1] == r"\textbf{解析：}\nopagebreak"
    assert sum(line.startswith(r"\KitHeading") for line in lines) == 1
    assert sum(line.startswith(r"\KitRow") for line in lines) == 1
    assert r"\addlinespace[1.9pt]" in lines
    assert any(r"\KitLocation{例1}{T01.002}{1.1}" in line for line in lines)


def test_numeric_contents_page_boundary():
    rows = [("1.1", "总量", 3), ("1.2", "比较", 11)]
    API["check_contents"]("1.1总量...31.2比较....11", rows)
    with pytest.raises(ValueError, match="目录标题或页码"):
        API["check_contents"]("1.1总量...301.2比较....11", rows)


def test_example_needs_explanation(tmp_path):
    data, base = sample(tmp_path)
    sections = data["volumes"][0]["sections"]
    sections.reverse()
    sections[0]["level"] = 1
    with pytest.raises(ValueError, match="通用讲解"):
        API["audit"](data, base)


def test_print_scale():
    template = (Path(__file__).resolve().parents[1] / "assets/print.tex").read_text(encoding="utf8")
    assert r"\fontsize{9}{12.75}\selectfont" in template
    assert r"\fontsize{8.6}{12.3}\selectfont" in template
    assert r"\fontsize{11}{14}\or\fontsize{10}{13}\or\fontsize{9}{12.75}" in template
