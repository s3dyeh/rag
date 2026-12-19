import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  PanelRight,
  Plus,
  Settings2,
  MessageSquare,
  ArrowUp,
  Paperclip,
  FileJson2,
  Check,
  X,
  CloudUpload,
  ArrowUpLeft,
  FileText,
  Copy,
  CircleAlert,
  Table2,
  LoaderCircle,
  Network,
  SlidersHorizontal,
  Trash2,
  ChevronLeft,
  TrendingUp,
  ArrowRightLeft,
  ChartNoAxesColumn,
  Database,
  Search,
} from "lucide-react";
import "./style.css";

const example = [
  [
    ArrowRightLeft,
    "مقارنة مؤشرين",
    "ما الفرق بين [المؤشر الأول] و[المؤشر الثاني] في [السنة]؟",
  ],
  [
    TrendingUp,
    "نسبة التغيّر",
    "كم نسبة التغير في [المؤشر] من [سنة البداية] إلى [سنة النهاية]؟",
  ],
  [ChartNoAxesColumn, "أعلى قيمة", "متى سجل [المؤشر] أعلى قيمة؟"],
];
const defaults = {
  graph: true,
  semantic: false,
  llm: false,
  semantic_links: false,
};
const newChat = () => ({ id: crypto.randomUUID(), messages: [] });
const invalid =
  "الملف غير صالح. اختر ملف pre_ingestion بصيغة JSON صادرًا عن S3dyeh PDF.";
const count = (n) => n.toLocaleString("en-US");
const stages = {
  checking: "فحص المتجهات المحفوظة",
  embedding: "توليد المتجهات وحفظها",
  saving: "حفظ النصوص والمراجع",
  graph: "ربط المؤشرات والجداول",
  ready: "اكتملت الفهرسة",
  failed: "توقفت الفهرسة",
};

function IndexReport({ job, retry }) {
  const ready = job.phase === "ready";
  const failed = job.phase === "failed";
  return (
    <section className="index-report" aria-label="فهرسة المصادر">
      <div className="index-heading" role="status">
        {ready ? (
          <Check />
        ) : failed ? (
          <CircleAlert />
        ) : (
          <LoaderCircle className="spin" />
        )}
        <b>{stages[job.phase]}</b>
        <strong dir="ltr">{job.percent}%</strong>
      </div>
      <progress aria-label="نسبة الفهرسة" value={job.percent} max="100" />
      <div className="index-meta">
        <bdi>{job.phase === "graph" || ready ? "pgvector" : job.source}</bdi>
        <bdi>{job.model}</bdi>
      </div>
      <dl>
        <div>
          <dt>المتجهات المحفوظة</dt>
          <dd>
            {count(job.stored)} / {count(job.total)}
          </dd>
        </div>
        <div>
          <dt>جديدة</dt>
          <dd>{count(job.written)}</dd>
        </div>
        <div>
          <dt>موجودة مسبقًا</dt>
          <dd>{count(job.existing)}</dd>
        </div>
        <div>
          <dt>توكنات الفهرسة</dt>
          <dd>{job.tokens == null ? "غير متاح" : count(job.tokens)}</dd>
        </div>
      </dl>
      <p>نصوص أُرسلت للتضمين في هذه العملية · {count(job.inputs)}</p>
      {failed && (
        <div role="alert">
          {job.error}
          {retry && <button onClick={retry}>استكمال الفهرسة</button>}
        </div>
      )}
    </section>
  );
}
function Brand() {
  return (
    <div className="brand" dir="ltr">
      <svg width="34" height="34" viewBox="0 0 36 36" aria-hidden="true">
        <path fill="#482cad" d="M3 21 17 13 33 20 33 26 19 34 3 27Z" />
        <path fill="#7856ed" d="M3 12 17 4 33 11 33 17 19 25 3 18Z" />
        <path fill="#b2a0ff" d="M3 12 17 4 33 11 19 19Z" />
        <path fill="#fff" d="M10 12 17 8 26 11 19 15Z" />
      </svg>
      S3dyeh
    </div>
  );
}
function Wave() {
  return (
    <svg className="wave" viewBox="0 0 390 112" aria-hidden="true">
      <defs>
        <linearGradient id="t">
          <stop stopColor="#9898ff" stopOpacity="0" />
          <stop offset=".21" stopColor="#869aff" />
          <stop offset=".49" stopColor="#6339ea" />
          <stop offset=".75" stopColor="#b883fe" />
          <stop offset="1" stopColor="#e0acff" stopOpacity="0" />
        </linearGradient>
      </defs>
      {Array.from({ length: 39 }, (_, i) => (
        <path
          key={i}
          fill="none"
          stroke="url(#t)"
          opacity={0.48 + i * 0.009}
          strokeWidth=".92"
          d={`M0 ${65 + i * 0.28} C80 ${66 + i * 0.26} 98 ${95 - i * 2.3} 156 ${60 - i * 0.8} S219 ${10 + i * 2.65} 265 ${61 + i * 0.5} S320 ${38 + i * 0.97} 390 65`}
        />
      ))}
    </svg>
  );
}
function Evidence({ rows = [] }) {
  return (
    rows.length > 0 && (
      <div className="grid">
        <table>
          <thead>
            <tr>
              {[
                "المؤشر",
                "السنة",
                "القيمة",
                "الوحدة",
                "الجدول",
                "الصفحة",
                "المصدر",
              ].map((k) => (
                <th key={k}>{k}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {[
                  "label",
                  "year",
                  "value",
                  "unit",
                  "table",
                  "page",
                  "file",
                ].map((k) => (
                  <td key={k}>
                    <bdi>{r[k] ?? "—"}</bdi>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  );
}
function Response({ item, show }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(item.answer);
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };
  return (
    <article>
      <div className="query" dir="auto">
        {item.question}
      </div>
      <div className="reply">
        <Brand />
        <div className="reply-text" dir="auto">
          {item.sources.length
            ? item.answer.split("\nالمصدر ")[0]
            : item.answer}
        </div>
        <div className="refs">
          {item.sources.map((s, i) => (
            <button key={i} title={s.file} onClick={() => show(item)}>
              <FileText />
              {s.table && <bdi>{s.table}</bdi>} ص {s.page}
            </button>
          ))}
        </div>
        <div className="actions">
          <button onClick={() => show(item)}>
            <Table2 />
            تفاصيل الإجابة
          </button>
          <button title="نسخ الإجابة مع المراجع" onClick={copy}>
            {copied ? <Check /> : <Copy />}
          </button>
        </div>
      </div>
    </article>
  );
}
function Dialog({ title, children, close }) {
  const dialog = useRef();
  useEffect(() => {
    dialog.current.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      onCancel={close}
      onClick={(e) => {
        if (e.target === dialog.current) close();
      }}
    >
      <div className="dialog">
        <header>
          <h2>{title}</h2>
          <button aria-label="إغلاق" onClick={close}>
            <X />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
function App() {
  const [drawer, setDrawer] = useState(() => innerWidth > 940),
    [modal, setModal] = useState(""),
    [books, setBooks] = useState([]),
    [options, setOptions] = useState(defaults);
  const [chats, setChats] = useState(() => [newChat()]),
    [selected, setSelected] = useState(0),
    [question, setQuestion] = useState(""),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [links, setLinks] = useState([]),
    [config, setConfig] = useState({}),
    [filter, setFilter] = useState("");
  const token = useRef(""),
    picker = useRef(),
    input = useRef(),
    view = useRef();
  const active = chats[selected],
    empty = !active.messages.length && busy !== "ask";
  const close = () => {
    setModal("");
    setError("");
  };
  const dismissDrawer = () => {
    if (innerWidth <= 940) setDrawer(false);
  };
  const currentFiles = useRef([]);
  const pendingFiles = useRef([]);
  const [index, setIndex] = useState(null);
  const reset = () => {
    setIndex(null);
    setSelected(0);
    setChats([newChat()]);
    setOptions(defaults);
    setLinks([]);
    setQuestion("");
    setFilter("");
  };
  const create = () => {
    if (busy) return;
    setError("");
    setQuestion("");
    dismissDrawer();
    if (chats[0].messages.length) setChats([newChat(), ...chats].slice(0, 50));
    setSelected(0);
    input.current?.focus();
  };
  async function api(url, method = "GET", data) {
    const raw = data instanceof FormData;
    const response = await fetch("/api/" + url, {
      method,
      headers: {
        "X-Rag-Client": "web",
        "X-Library": token.current,
        ...(raw ? {} : { "Content-Type": "application/json" }),
      },
      body: raw ? data : JSON.stringify(data),
    });
    const json = await response.json().catch(() => ({}));
    if (response.status === 410) {
      token.current = "";
      currentFiles.current = [];
      setBooks([]);
      reset();
    }
    if (!response.ok)
      throw new Error(
        typeof json.detail === "string"
          ? json.detail
          : response.status === 413
            ? invalid
            : "تعذّر تنفيذ الطلب. تحقّق من الخدمة وحاول مجددًا.",
      );
    return json;
  }
  async function perform(label, fn) {
    if (busy) return;
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof TypeError ? "تعذّر الاتصال بالخادم." : e.message);
    } finally {
      setBusy("");
    }
  }
  useEffect(() => {
    api("health")
      .then(setConfig)
      .catch(() => setError("تعذر الاتصال بالخادم."));
  }, []);
  useEffect(() => {
    if (view.current) view.current.scrollTop = view.current.scrollHeight;
  }, [active, busy]);
  async function upload(files) {
    if (!files.length || busy) return;
    const incoming = [...currentFiles.current, ...files];
    pendingFiles.current = incoming;
    setModal("");
    dismissDrawer();
    await perform("upload", async () => {
      setBooks([]);
      reset();
      currentFiles.current = [];
      if (
        incoming.length > 12 ||
        incoming.some((f) => !f.name.toLowerCase().endsWith(".json")) ||
        incoming.reduce((t, f) => t + f.size, 0) > 128 * 1024 * 1024
      ) {
        if (token.current) await api("books", "DELETE");
        token.current = "";
        throw new Error(invalid);
      }
      const body = new FormData();
      for (const file of incoming) body.append("files", file);
      const data = await api("books", "POST", body);
      token.current = data.token;
      let job = data.index;
      if (job) {
        setOptions({ ...defaults, semantic: true });
        setIndex(job);
        let failures = 0;
        while (job.phase !== "ready") {
          if (job.phase === "failed") return;
          await new Promise((resolve) => setTimeout(resolve, 850));
          try {
            job = await api("index");
            failures = 0;
            setIndex(job);
          } catch (e) {
            if (!token.current) throw e;
            if (++failures >= 4) {
              setIndex({
                ...job,
                phase: "failed",
                error: "انقطع الاتصال أثناء المتابعة. يمكنك إعادة المحاولة.",
              });
              return;
            }
          }
        }
      }
      currentFiles.current = data.books.map(
        (b, i) => incoming[b.file_index ?? i],
      );
      pendingFiles.current = [];
      setBooks(data.books);
    });
  }
  function removeAll() {
    perform("remove", async () => {
      await api("books", "DELETE");
      token.current = "";
      currentFiles.current = [];
      setBooks([]);
      reset();
      close();
    });
  }
  function ask() {
    if (busy) return;
    if (!books.length) {
      openFiles();
      return;
    }
    const text = question.trim();
    if (!text) return;
    perform("ask", async () => {
      const result = await api("ask", "POST", {
        ...options,
        thread: active.id,
        question: text,
      });
      setChats(
        chats.map((c) =>
          c === active
            ? { ...c, messages: [...c.messages, { ...result, question: text }] }
            : c,
        ),
      );
      setQuestion("");
    });
  }
  function review(link, status) {
    perform("review", async () => {
      if (link)
        await api("links/" + link.id, "PUT", { version: link.version, status });
      setLinks(
        await api("links", "POST", {
          ...options,
          semantic_links: !link && options.semantic_links && options.graph,
        }),
      );
      setModal("links");
    });
  }
  function template(text) {
    setQuestion(text);
    input.current.focus();
    input.current.setSelectionRange(text.indexOf("["), text.indexOf("]") + 1);
  }
  const notice = error && (
    <div role="alert">
      <CircleAlert />
      {error}
      <button aria-label="إخفاء التنبيه" onClick={() => setError("")}>
        <X />
      </button>
    </div>
  );
  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 941px)");
    const resize = () => setDrawer(desktop.matches);
    desktop.addEventListener("change", resize);
    return () => desktop.removeEventListener("change", resize);
  }, []);
  const openFiles = () => {
    if (!busy) {
      setError("");
      setModal("sources");
    }
  };
  const fileList = books.map((b) => (
    <button className="source" key={b.id} onClick={() => setModal(b)}>
      <FileJson2 />
      <span>
        <bdi>{b.name}</bdi>
        <small>
          {count(b.records)} سجل · {count(b.pages)} صفحة
        </small>
      </span>
    </button>
  ));
  return (
    <div
      className={"shell " + (drawer ? "expanded" : "")}
      onDrop={(e) => {
        e.preventDefault();
        upload(e.dataTransfer.files);
      }}
      onDragOver={(e) => e.preventDefault()}
    >
      <input
        ref={picker}
        hidden
        type="file"
        accept=".json,application/json"
        multiple
        onChange={(e) => {
          upload(e.target.files);
          e.target.value = "";
        }}
      />
      {drawer && <div className="shade" onClick={dismissDrawer} />}
      {drawer && (
        <aside>
          <header>
            <Brand />
            <button onClick={() => setDrawer(false)} title="طي القائمة">
              <PanelRight />
            </button>
          </header>
          <button className="new" onClick={create} disabled={!!busy}>
            <Plus />
            محادثة جديدة
          </button>
          <div className="group">
            <h3>مصادر البيانات</h3>
            <button title="إدارة المصادر" onClick={openFiles}>
              <Plus />
            </button>
          </div>
          <div className="sources">{fileList}</div>
          {!books.length && (
            <button className="add" onClick={openFiles}>
              <CloudUpload />
              إضافة ملف بيانات
            </button>
          )}
          <div className="group">
            <h3>المحادثات</h3>
            {chats.some((c) => c.messages.length > 0) && <Search />}
          </div>
          {chats.some((c) => c.messages.length > 0) && (
            <input
              className="filter"
              placeholder="ابحث في المحادثات"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          )}
          <nav>
            {chats.map((c, i) => {
              let title = c.messages[0]?.question || "محادثة جديدة";
              return (
                title.includes(filter) && (
                  <button
                    key={c.id}
                    disabled={!!busy}
                    className={i === selected ? "current" : ""}
                    onClick={() => {
                      setSelected(i);
                      setQuestion("");
                      dismissDrawer();
                    }}
                  >
                    <MessageSquare />
                    <span>{title}</span>
                  </button>
                )
              );
            })}
          </nav>
          <footer>
            {books.length > 1 && (
              <button onClick={() => review()} disabled={!!busy}>
                <Network />
                مراجعة الروابط
              </button>
            )}
            <button onClick={() => setModal("settings")}>
              <Settings2 />
              الإعدادات
              <ChevronLeft />
            </button>
          </footer>
        </aside>
      )}
      <main>
        <header className="bar">
          <section>
            {!drawer && (
              <>
                <button title="فتح القائمة" onClick={() => setDrawer(true)}>
                  <PanelRight />
                </button>
                <Brand />
              </>
            )}
            <span className="title">المساعد الإحصائي</span>
          </section>
          <section>
            <button className="mode" onClick={() => setModal("settings")}>
              <i />
              {options.semantic || options.llm || options.semantic_links
                ? "OpenAI"
                : "بحث محلي"}
              <SlidersHorizontal />
            </button>
            <button
              title="محادثة جديدة"
              className="mini"
              disabled={!!busy}
              onClick={create}
            >
              <Plus />
            </button>
          </section>
        </header>
        <div ref={view} className={"view " + (empty ? "welcome" : "")}>
          {empty && (busy === "upload" || index?.phase === "failed") ? (
            index ? (
              <IndexReport
                job={index}
                retry={() => upload(pendingFiles.current)}
              />
            ) : (
              <div className="loading">
                <LoaderCircle />
                جارٍ رفع الملفات والتحقق من محتواها…
              </div>
            )
          ) : empty ? (
            <div className="hero">
              <Wave />
              <h1>ماذا تريد أن تعرف؟</h1>
              <p>
                {books.length
                  ? "اسأل عن بياناتك وراجع الأرقام في صفحاتها الأصلية."
                  : config.auto_index
                    ? "عند الرفع تُرسل النصوص الجديدة إلى OpenAI للفهرسة المدفوعة."
                    : "أضف ملف بيانات، ثم اسأل عن الأرقام وقارن بين المؤشرات."}
              </p>
            </div>
          ) : (
            <div className="stream">
              {active.messages.map((item, i) => (
                <Response item={item} key={i} show={setModal} />
              ))}
              {busy === "ask" && (
                <>
                  <div className="query">{question}</div>
                  <div className="loading">
                    <LoaderCircle />
                    أبحث في المصادر…
                  </div>
                </>
              )}
            </div>
          )}
        </div>
        <div className={"bottom " + (empty ? "floating" : "")}>
          {!modal && notice}
          {index?.phase === "ready" && !!books.length && (
            <button className="index-summary" onClick={() => setModal("index")}>
              <Check />{" "}
              <span>
                فهرسة 100% · {count(index.stored)} متجه ·{" "}
                {index.tokens == null
                  ? "الاستهلاك غير متاح"
                  : count(index.tokens) + " توكن"}
              </span>{" "}
              <ChevronLeft />
            </button>
          )}
          <div className="composer">
            <textarea
              ref={input}
              value={question}
              rows={2}
              maxLength={4096}
              placeholder="اكتب سؤالك هنا…"
              aria-label="سؤالك"
              disabled={!!busy}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  ask();
                }
              }}
            />
            <div className="controls">
              <button className="attach" disabled={!!busy} onClick={openFiles}>
                <Paperclip />
                {busy === "upload"
                  ? "جارٍ فحص الملف وفهرسته…"
                  : books.length
                    ? "المصادر (" + books.length + ")"
                    : "إضافة مصدر"}
              </button>
              <button
                className="send"
                title="إرسال"
                disabled={!!busy}
                onClick={ask}
              >
                {busy ? <LoaderCircle className="spin" /> : <ArrowUp />}
              </button>
            </div>
          </div>
          {empty && (
            <div className="suggestions">
              {example.map(([Icon, label, text]) => (
                <button
                  key={label}
                  disabled={!!busy}
                  onClick={() => template(text)}
                >
                  <Icon />
                  {label}
                  <ArrowUpLeft />
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="footnote">
          راجع الأرقام في مصادرها قبل الاعتماد عليها.
        </div>
      </main>
      {modal && (
        <Dialog
          close={close}
          title={
            modal === "index"
              ? "تقرير الفهرسة"
              : modal === "sources"
                ? "مصادر البيانات"
                : modal === "settings"
                  ? "إعدادات البحث"
                  : modal === "links"
                    ? "مراجعة الروابط"
                    : modal.name
                      ? "تفاصيل المصدر"
                      : "تفاصيل الإجابة"
          }
        >
          {notice}
          {modal === "index" && index && <IndexReport job={index} />}
          {modal === "sources" && (
            <>
              <button
                className="drop"
                onClick={() => picker.current.click()}
                disabled={!!busy}
              >
                <CloudUpload />
                <b>اسحب الملفات هنا أو انقر للاختيار</b>
                <span dir="ltr">pre_ingestion.json</span>
              </button>
              {config.auto_index && (
                <p className="note">
                  يفهرس OpenAI النصوص الجديدة تلقائيًا باستخدام{" "}
                  <bdi>{config.auto_index}</bdi> وتُحفظ المتجهات في pgvector.
                  تُحتسب رسوم على النصوص المرسلة.
                </p>
              )}
              <p>
                اختر تصديرًا واحدًا أو أكثر من S3dyeh PDF، حتى ١٢ ملفًا بحجم
                إجمالي ١٢٨ ميغابايت. تغيير المصادر يبدأ محادثة جديدة ويمسح سجل
                الجلسة.
              </p>
              {fileList}
              {!!books.length && (
                <button className="remove" onClick={removeAll}>
                  <Trash2 />
                  إزالة كل المصادر من الجلسة
                </button>
              )}
            </>
          )}
          {modal === "settings" && (
            <>
              {Object.entries({
                graph: "ربط المؤشرات والجداول عبر LightRAG",
                semantic: "البحث الدلالي للأسئلة عبر OpenAI",
                llm: "صياغة الإجابات عبر OpenAI",
                semantic_links: "اقتراح روابط بين الكتب عبر OpenAI",
              }).map(([key, label]) => (
                <label className="option" key={key}>
                  {label}
                  <input
                    type="checkbox"
                    checked={options[key]}
                    disabled={
                      busy !== "" ||
                      (key !== "graph" && !config.openai) ||
                      (key === "semantic_links" && !options.graph)
                    }
                    onChange={(e) =>
                      setOptions({
                        ...options,
                        [key]: e.target.checked,
                        ...(key === "graph" && !e.target.checked
                          ? { semantic_links: false }
                          : {}),
                      })
                    }
                  />
                </label>
              ))}
              <p>
                {config.openai
                  ? (config.auto_index
                      ? "الفهرسة عند الرفع تلقائية ومدفوعة حتى لو عطّلت البحث الدلالي للأسئلة. "
                      : "") +
                    "عند تفعيل الخيارات قد تُرسل الأسئلة والحقائق اللازمة إلى OpenAI وتُحتسب رسوم."
                  : "خيارات OpenAI تحتاج إلى إعداد مفتاح الخدمة على الخادم."}
              </p>
              <div className="note">
                <Database />
                تخزين المتجهات ·{" "}
                {config.storage === "pgvector"
                  ? "PostgreSQL / pgvector"
                  : "محلي"}
              </div>
            </>
          )}
          {modal === "links" && (
            <>
              {!links.length && (
                <p>
                  لا توجد روابط للمراجعة حاليًا. يمكنك تفعيل الاقتراحات من
                  الإعدادات ثم إعادة فتح المراجعة.
                </p>
              )}
              {links.map((link) => (
                <section key={link.id} className="review">
                  <b>التشابه {Math.round(link.similarity * 100)}٪</b>
                  {link.conflicts.length > 0 && (
                    <p>تعارض في السنوات {link.conflicts.join("، ")}</p>
                  )}
                  <Evidence rows={link.rows} />
                  <div className="actions">
                    {Object.entries({
                      approved: "اعتماد",
                      rejected: "رفض",
                      pending: "انتظار",
                    }).map(([s, name]) => (
                      <button
                        disabled={!!busy || link.status === s}
                        key={s}
                        onClick={() => review(link, s)}
                      >
                        {link.status === s && <Check />}
                        {name}
                      </button>
                    ))}
                  </div>
                </section>
              ))}
            </>
          )}
          {modal.name && (
            <>
              <bdi>{modal.name}</bdi>
              <p>
                {count(modal.records)} سجل · {count(modal.pages)} صفحة
              </p>
              <details>
                <summary>تقرير المعالجة</summary>
                <pre>{JSON.stringify(modal.usage, null, 2)}</pre>
              </details>
            </>
          )}
          {modal.answer && (
            <>
              <p className="full">{modal.answer}</p>
              <Evidence rows={modal.rows} />
              <details>
                <summary>بيانات الاسترجاع</summary>
                <pre>{JSON.stringify(modal.details, null, 2)}</pre>
              </details>
            </>
          )}
        </Dialog>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")).render(<App />);
