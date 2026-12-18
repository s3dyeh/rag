"""Loopback-only Arabic chat for S3dyeh statistical books."""

import argparse
import os
from base64 import b64encode
from html import escape
from pathlib import Path

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
import gradio as gr

from .answers import cell_label, relation_label, result_cells, status_label
from .books import StatisticalBook
from .conversation import Conversation
from .exports import INVALID, MAX_BYTES
from .provider import ENV_FILE
from .retrieval import (
    DEFAULT_INDEX,
    books_of,
    file_usage,
    retrieve,
    review_links,
    valid_question,
)
from .reviews import STATES, LinkReviews, conflicting_years, review_cells

HEADERS = [
    "المؤشر",
    "السنة",
    "القيمة",
    "الوحدة",
    "الترتيب",
    "الجدول",
    "صفحة PDF",
    "الحالة",
    "الكتاب",
    "العلاقة",
]
UI = Path(__file__).with_name("ui")


def stylesheet():
    css = (UI / "chat.css").read_text(encoding="utf-8")
    for asset in ("arabic-400.woff2", "arabic-700.woff2", "mark.svg", "welcome.svg"):
        mime = "font/woff2" if asset.endswith(".woff2") else "image/svg+xml"
        content = b64encode((UI / asset).read_bytes()).decode()
        css = css.replace(f"url({asset})", f"url(data:{mime};base64,{content})")
    return css


def load_exports(paths):
    """Validate the whole selection atomically. Never run a PDF or ZIP parser here."""
    paths = [Path(p) for p in paths]
    try:
        if (
            any(p.suffix.lower() != ".json" for p in paths)
            or sum(p.stat().st_size for p in paths) > MAX_BYTES
        ):
            raise ValueError(INVALID)
        return books_of([StatisticalBook.read(p) for p in paths])
    except Exception as exc:
        raise ValueError(INVALID) from exc


def source_info(book):
    if book == []:
        return f'<div class="invalid" role="alert">{INVALID}</div>'
    if not book:
        return '<div class="empty">لم تُضف أي مصادر بعد</div>'
    return "".join(
        f'<div class="document"><bdi>{escape(b.source)}</bdi><small>{len(b.content_list):,} سجل</small></div>'
        for b in books_of(book)
    )


def table_rows(book, hits):
    records = []
    for c in result_cells(book, hits):
        label = "اقتراح" if hits["suggestions"] else "مباشر"
        if "book" in c:
            label = "رابط معتمد"
        records.append((c, c.get("book", book.reference)["file"], label))
    records.extend(
        (link["cell"], link["book"]["file"], relation_label(link))
        for link in hits.get("graph", {}).get("related", [])
    )
    return _grid(records)


def _grid(records):
    return [
        [
            cell_label(c),
            str(c.get("year", "—")),
            c["value"],
            c.get("unit", "—"),
            str(c.get("rank") or "—"),
            c.get("table_ref") or c["table_id"],
            str(c["source_page"]),
            status_label(c) or "—",
            source,
            relation,
        ]
        for c, source, relation in records
    ]


class ChatHistory(list):
    """Carry the same compact focus for callers of answer() outside Gradio."""

    focus = None


async def answer(
    book,
    question,
    history,
    semantic,
    folder,
    llm=False,
    graph=True,
    semantic_links=False,
    *,
    focus=None,
):
    question = question.strip()
    if not valid_question(question):
        raise gr.Error("اكتب سؤالًا قصيرًا.")
    if book is None:
        raise gr.Error("اختر كتابًا أولًا.")
    session = (
        Conversation(focus or getattr(history, "focus", None))
        if history
        else Conversation()
    )
    try:
        hits = await retrieve(
            book,
            folder,
            question,
            embedding="openai" if semantic else "local",
            llm=llm,
            graph=graph,
            semantic_links=semantic_links,
            conversation=session,
        )
        selected = next(b for b in books_of(book) if b.doc_id == hits["doc_id"])
        message, rows = hits["answer"], table_rows(selected, hits)
    except Exception as exc:
        if "OPENAI_API_KEY" in str(exc) or "401" in str(exc):
            raise gr.Error("راجع OPENAI_API_KEY في ملف .env ثم أعد المحاولة.") from None
        raise gr.Error(
            "تعذّر إكمال البحث. راجع إعدادات الاتصال والفهرس والكتاب."
        ) from None
    messages = ChatHistory(history)
    messages.extend(
        [
            {"role": "user", "content": question},
            {"role": "assistant", "content": message},
        ]
    )
    messages.focus = session.focus
    return messages, "", rows, hits


def review_panel(initial, folder, book_state, semantic_links):
    """Use IDs from the current server-side selection, never rows posted by the browser."""

    def store(book):
        if book == []:
            raise gr.Error(INVALID)
        if not (book or initial) or len(books_of(book or initial)) < 2:
            raise gr.Error("اختر كتابين على الأقل لمراجعة الروابط.")
        return LinkReviews(folder, books_of(book or initial))

    def preview(repo, link):
        cells = review_cells(repo.books, link["members"])
        cells.sort(key=lambda c: (c["year"], c["book"]["file"]))
        status = STATES[link["status"]]
        rows = _grid((c, c["book"]["file"], status) for c in cells)
        summary = f"{status} · درجة التشابه {link['similarity']:.3f}"
        if conflicts := conflicting_years(cells):
            summary += " · تعارض يمنع الحساب للسنوات " + "، ".join(map(str, conflicts))
        if link["updated"]:
            summary += f" · آخر تعديل {link['updated']} UTC"
        return (link["id"], link["version"]), summary, rows

    def render(repo, links, current=None):
        def choice(link):
            labels = []
            for doc, ids in link["members"].items():
                b = repo.books[doc]
                c = b.by_id[ids[0]]["metadata"]
                labels.append(f"{cell_label(c)} ({b.source})")
            return (STATES[link["status"]] + " · " + " ↔ ".join(labels), link["id"])

        choices = [
            choice(r)
            for r in sorted(
                links.values(),
                key=lambda r: (r["status"] != "pending", -r["similarity"]),
            )
        ]
        if not choices:
            return reset(
                "لا توجد روابط محفوظة. لتوليد اقتراحات جديدة فعّل خيار اقتراح المؤشرات عبر OpenAI ثم أعد العرض."
            )
        current = current or choices[0][1]
        remaining = sum(r["status"] == "pending" for r in links.values())
        dropdown = gr.Dropdown(
            choices=choices,
            value=current,
            label=f"اختر الرابط · {remaining} بانتظار المراجعة من {len(choices)}",
            interactive=True,
        )
        return dropdown, *preview(repo, links[current])

    def reset(note=""):
        return gr.Dropdown(choices=[], value=None, label="اختر الرابط"), None, note, []

    async def refresh(book, discover):
        repo = store(book)
        try:
            links = await review_links(
                list(repo.books.values()), folder, discover=discover
            )
        except Exception:
            raise gr.Error(
                "تعذّر تحميل الروابط. راجع إعدادات الفهرس ومفتاح OpenAI إذا فعّلت الاقتراحات."
            ) from None
        return render(repo, links)

    def choose(book, uid):
        repo = store(book)
        link = repo.load().get(uid)
        if not link:
            raise gr.Error("أعد عرض الروابط للكتب الحالية.")
        return preview(repo, link)

    def decide(action):
        def save(book, uid, shown):
            repo = store(book)
            if not shown or shown[0] != uid:
                raise gr.Error("اعرض الرابط قبل اتخاذ القرار.")
            try:
                repo.decide(uid, action, shown[1])
            except ValueError:
                raise gr.Error("تغيّر الرابط. أعد عرض القائمة قبل الحفظ.") from None
            return render(repo, repo.load(), uid)

        return save

    with gr.Accordion("مراجعة الروابط الدلالية", open=False, elem_id="reviews"):
        gr.Markdown(
            "راجع المؤشرين والسنوات والوحدات قبل الاعتماد. القرار يشمل السلسلتين ويُحفظ محليًا للأسئلة التالية. فعّل اقتراح المؤشرات لاكتشاف روابط جديدة عبر OpenAI."
        )
        refresh_button = gr.Button("عرض الروابط وتحديثها")
        choice = gr.Dropdown(choices=[], label="اختر الرابط", interactive=True)
        shown = gr.State(None)
        note = gr.Textbox(label="حالة الرابط", interactive=False)
        rows = gr.Dataframe(
            headers=HEADERS,
            datatype="str",
            label="القيم في الكتابين",
            interactive=False,
            wrap=True,
        )
        outputs = [choice, shown, note, rows]
        refresh_button.click(
            refresh, [book_state, semantic_links], outputs, concurrency_id="books"
        )
        choice.input(choose, [book_state, choice], outputs[1:], concurrency_id="books")
        with gr.Row():
            for action, label, variant in (
                ("approved", "اعتماد الرابط", "primary"),
                ("rejected", "رفض الرابط", "stop"),
                ("pending", "إعادة للمراجعة", "secondary"),
            ):
                gr.Button(label, variant=variant).click(
                    decide(action),
                    [book_state, choice, shown],
                    outputs,
                    concurrency_id="books",
                )
    return outputs, reset


def build_app(
    initial: StatisticalBook | list[StatisticalBook] | None,
    folder: Path,
    *,
    config: Path | None = None,
):
    def metrics(book):
        return file_usage(books_of(book)) if book else []

    def load_book(path):
        try:
            book = load_exports(path) if path else None
        except ValueError:
            book = []
            gr.Warning(INVALID)
        active = initial if book is None else book
        return (
            book,
            source_info(active),
            metrics(active),
            None,
            [],
            "",
            [],
            {},
            False,
            False,
            False,
            *reset_reviews(),
        )

    async def respond(
        book, question, history, semantic, llm, graph, semantic_links, context
    ):
        if book == []:
            raise gr.Error(INVALID)
        result = await answer(
            initial if book is None else book,
            question,
            history,
            semantic,
            folder,
            llm,
            graph,
            semantic_links,
            focus=context,
        )
        return (*result, result[0].focus)

    with gr.Blocks(title="S3dyeh | الكتب الإحصائية", analytics_enabled=False) as app:
        # Keep the shared read-only book out of Gradio's per-session config.
        book = gr.State(None, time_to_live=3600)
        context = gr.State(None, time_to_live=3600)
        with gr.Row(elem_id="topbar"):
            gr.HTML(
                '<div class="brand"><strong>S3dyeh</strong><span>المساعد الإحصائي</span></div>',
                elem_id="brand",
            )
            clear = gr.Button("محادثة جديدة", elem_id="fresh", scale=0, min_width=140)
        with gr.Row(elem_id="studio"):
            with gr.Column(elem_id="library", min_width=0, scale=1):
                gr.HTML('<h2 class="section files">المصادر</h2>')
                upload = gr.File(
                    label="ملفات pre_ingestion بصيغة JSON",
                    show_label=False,
                    file_count="multiple",
                    height=142,
                    elem_id="files",
                )
                source = gr.HTML(source_info(initial), elem_id="source")
                with gr.Accordion("تفاصيل المعالجة", open=False, elem_id="usage"):
                    usage = gr.JSON(value=metrics(initial), show_label=False)
                gr.HTML('<h2 class="section settings">إعدادات البحث</h2>')
                graph = gr.Checkbox(label="ربط المؤشرات عبر LightRAG", value=True)
                semantic = gr.Checkbox(label="البحث الدلالي عبر OpenAI", value=False)
                llm = gr.Checkbox(label="صياغة الإجابات عبر OpenAI", value=False)
                semantic_links = gr.Checkbox(
                    label="اقتراح روابط عبر OpenAI", value=False
                )
                gr.Markdown(
                    "عند تفعيل خيارات OpenAI قد تُرسل النصوص والأسئلة والحقائق المطلوبة للخدمة، وقد تُطبّق رسوم.",
                    elem_id="privacy",
                )
            with gr.Column(elem_id="desk", min_width=0, scale=3):
                with gr.Column(elem_id="conversation", min_width=0):
                    with gr.Row(elem_id="conversation-head"):
                        gr.HTML('<h2 class="section bubble">المحادثة</h2>')
                        mode = gr.HTML(
                            '<span class="local">بحث محلي</span>', elem_id="mode"
                        )

                    def mode_label(*options):
                        if any(options):
                            return '<span class="cloud">خيارات OpenAI مفعّلة</span>'
                        return '<span class="local">بحث محلي</span>'

                    options = [semantic, llm, semantic_links]
                    gr.on(
                        [c.change for c in options],
                        mode_label,
                        options,
                        mode,
                        queue=False,
                        show_progress="hidden",
                    )
                    chat = gr.Chatbot(
                        label="المحادثة",
                        show_label=False,
                        buttons=["copy"],
                        elem_id="chat",
                        rtl=True,
                        height="clamp(290px, 42dvh, 650px)",
                        render_markdown=False,
                        placeholder="ماذا تريد أن تعرف؟",
                    )
                    shortcuts = []
                    with gr.Row(elem_id="questions"):
                        for key, label, prompt in (
                            (
                                "compare",
                                "مقارنة قيمتين",
                                "ما الفرق بين [المؤشر الأول] و[المؤشر الثاني] في [السنة]؟",
                            ),
                            (
                                "change",
                                "نسبة التغيّر",
                                "كم نسبة التغير في [المؤشر] من [سنة البداية] إلى [سنة النهاية]؟",
                            ),
                            (
                                "rank",
                                "أعلى قيمة",
                                "ما أعلى قيمة لـ [المؤشر] خلال [الفترة]؟",
                            ),
                        ):
                            shortcuts.append(
                                (
                                    gr.Button(label, elem_id=key, min_width=0, scale=0),
                                    prompt,
                                )
                            )
                    with gr.Row(elem_id="compose"):
                        question = gr.Textbox(
                            placeholder="اكتب سؤالك عن البيانات هنا…",
                            show_label=False,
                            container=False,
                            max_lines=5,
                            elem_id="ask",
                        )
                        send = gr.Button(
                            "إرسال",
                            variant="primary",
                            scale=0,
                            min_width=104,
                            elem_id="send",
                        )
                    for button, prompt in shortcuts:
                        button.click(lambda s=prompt: s, outputs=question, queue=False)
                with gr.Accordion("الأرقام ومراجعها", open=False, elem_id="citations"):
                    table = gr.Dataframe(
                        headers=HEADERS,
                        datatype="str",
                        show_label=False,
                        interactive=False,
                        wrap=True,
                    )
                    with gr.Accordion("تفاصيل الاسترجاع ومراجع الخلايا", open=False):
                        details = gr.JSON()
                review_outputs, reset_reviews = review_panel(
                    initial, folder, book, semantic_links
                )
        gr.on(
            [send.click, question.submit],
            respond,
            [book, question, chat, semantic, llm, graph, semantic_links, context],
            [chat, question, table, details, context],
            api_name="ask",
            concurrency_id="books",
        )
        upload.change(
            load_book,
            upload,
            [
                book,
                source,
                usage,
                context,
                chat,
                question,
                table,
                details,
                semantic,
                llm,
                semantic_links,
                *review_outputs,
            ],
            concurrency_id="books",
        )
        clear.click(
            lambda: ([], "", [], {}, None),
            outputs=[chat, question, table, details, context],
            concurrency_id="books",
        )
    return app


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", nargs="?", type=Path, help="pre_ingestion.json")
    cli.add_argument("--also", type=Path, action="append", default=[])
    cli.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    cli.add_argument("--port", type=int)
    cli.add_argument("--no-browser", action="store_true")
    args = cli.parse_args()
    paths = ([args.source] if args.source else []) + args.also
    try:
        initial = load_exports(paths) if paths else None
    except ValueError:
        cli.error(INVALID)
    app = build_app(initial, args.index)
    app.queue(default_concurrency_limit=1).launch(
        server_name="127.0.0.1",
        server_port=args.port,
        share=False,
        inbrowser=not args.no_browser,
        footer_links=[],
        css=stylesheet(),
        max_file_size=MAX_BYTES,
        theme=gr.themes.Soft(primary_hue="teal", font=["Arial", "sans-serif"]),
        blocked_paths=[str(ENV_FILE)],
    )


if __name__ == "__main__":
    main()
