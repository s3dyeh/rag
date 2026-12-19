# RealKnowledgeHub-RAG

اسأل بالفصحى أو باللهجة الخليجية أو بالإنجليزية. يجيب النظام بالعربية، ويذكر اسم الكتاب والجدول ورقم الصفحة. اذكر المؤشر والسنة في كل سؤال.

- شكثر كانت الصادرات السلعية في ٢٠٢٤؟
- بغيت أعرف كم زادت الصادرات السلعية من ٢٠٢٣ لين ٢٠٢٤؟
- عطني متوسط الواردات السلعية من ٢٠٢١ لين ٢٠٢٤.
- وش أعلى سنة للصادرات السلعية؟
- شنو الفرق بين ٢٠٢٣ و٢٠٢٤ في Merchandise Exports؟

This standalone Arabic and English yearbook assistant uses S3dyeh PDF for extraction, passage eligibility, exact cell lookup, currency recognition, years and comparisons. Use the current sibling checkout with its currency and vocabulary modules. The project installs LightRAG from the lockfile. It runs independently of RAG-Anything.

For a single query, the runner checks released facts across the selected books before opening any vector index. Resolved cells and calculations return `embedding: null`. They can still use the local LightRAG graph. The optional semantic indicator matcher and answer writer can independently call OpenAI when enabled.

If no book resolves the question, the adapter writes each observation directly to LightRAG’s text and vector stores. It preserves the source ID and page, skips generative entity extraction and reuses persisted vectors on retry. The default local mode uses hashed word features. OpenAI semantic search and OpenAI answer generation are independent options.

## Arabic-first questions

`interpret()` in `query.py` handles standalone questions and completed follow-ups. Gulf expressions, letter forms, years and currency constraints are processed on the query side. Book text, evidence IDs, saved review decisions and existing vectors stay unchanged. The response includes `query.original`, `query.normalized` and `query.intent`.

An inclusive period such as `من ٢٠٢١ لين ٢٠٢٤` includes the intermediate years for sums, averages and rankings. For growth, the two years are endpoints. The sign comes from the observed numbers. Incomplete series and ambiguous questions do not authorize arithmetic on approximate matches.

The optional OpenAI semantic search sends the effective question and its normalized wording together when they differ. It reuses these vectors across the selected books, merges duplicate hits by best similarity and filters incompatible amounts, years and units. The extra wording can increase token usage. With a resolved local question, no query embedding is needed. Optional OpenAI wording is checked for Arabic connectors. Verbatim indicator names and source titles can remain in their original language.

## Chapter scope

For single-book questions the assistant recognizes short section dividers in the released passages, then uses the question, table reference or conversation anchor to select a chapter. A scoped response includes `chapter.title`, `chapter.start_page` and `chapter.end_page` with one-based physical PDF pages. The chapter boundary is inferred at query time. Existing whole-book indexes can be reused.

Exact lookup, chart captions, prose, fallback suggestions and graph neighbors share the selected scope. A provisional label needs a status on the cell or a matching footnote marker on its table page. When a cover is absent or a chapter cannot be identified unambiguously, retrieval can still operate at book level. Cross-book questions keep the existing reviewed-link pipeline. Test chapter detection on new layouts before relying on it.

## Trade yearbooks

For a single book with recognizable trade tables, the assistant first checks whether it can answer from released cells, header dimensions and chapter notes. It resolves merchandise flows, HS sections, SITC groups, destination countries, customs outlets, regional shares and balance of payments accounts. It keeps value and weight separate and identifies the denominator when converting or comparing shares. If the year is missing it states which latest available year without a provisional flag it used. A missing flag does not establish finality.

These replies carry `retrieval_method="statistical"` and per-page sources. A `limited` answer identifies missing coverage. A `clarification` asks for the missing classification or trade direction. An exact answer can complete before the vector lookup, even when OpenAI embeddings are enabled. The general retrieval path handles other queries and cross-book comparisons. The trade vocabulary is domain-specific and should be evaluated on each new publication.

For a clean JSON input, use the current sibling PDF package. Its `chart_scopes` field records the chart type and labelled years separately from table values. Unverified chart estimates never supply arithmetic operands.

## Try it on Windows

Run from this checkout, with `RealKnowledgeHub-PDF` in a sibling directory. Skip installation when the virtual environment is already prepared.

```powershell
uv sync --locked --python 3.13
```

For the React interface, run `start-web.cmd` on Windows or use the commands below. The FastAPI service serves the compiled frontend and API from the same origin. Start with an empty library, then select one or more JSON exports in **إضافة مصدر**. Web uploads accept full and retrieval exports of schema `realsoft.pre_ingestion` version `1.0`. File names are arbitrary. The current limits are 12 files and 128 MiB combined. An invalid selection clears the prior context and displays **الملف غير صالح**.

```powershell
npm --prefix web ci
npm --prefix web run build
.venv/Scripts/python.exe -m uvicorn realknowledgehub_rag.api:create_app --factory --host 127.0.0.1 --port 8790
```

Visit [the local application](http://127.0.0.1:8790). Keep this single-user service on loopback. Each active selection uses an opaque token. Chat focus expires after one hour of inactivity or when evicted from the three most recent selections. The tab holds chat history in memory. Refreshing starts a new selection. Vector indexes, text evidence and review decisions can persist on disk. The default local store is NanoVectorDB. [The private Docker deployment](deploy/README.md) uses LightRAG PGVectorStorage for vectors, with its own PostgreSQL instance, and a volume for the graph, text and review decisions. The pgvector upload profile requires a server-side OpenAI key. It automatically indexes released content with `text-embedding-3-small` (1,536 dimensions) before enabling questions. The OpenAI search switch controls query-time semantic fallback only. Generated answers and semantic link discovery remain opt-in. The offline NanoVectorDB profile retains on-demand indexing.

### Upload progress and resuming

On Windows, start Docker Desktop and run `start-web.cmd --pgvector` to use the automatic upload profile on [localhost](http://127.0.0.1:8792). It starts the vector service from the same Compose definition as the hosted app, in the separate `s3dyeh-rag-local` project. Only the loopback address on port 15491 is used for PostgreSQL. Put the OpenAI key in the project's ignored `.env`. Preserve the generated `.runtime/postgres.env`, `.runtime/index` and the Docker volume `s3dyeh-rag-local_pgdata` across restarts. Never commit the runtime directory. Closing the API leaves the database available. Run the same command again after restarting Docker.

With pgvector, `POST /api/books` validates the entire selection before allowing billable work. It returns 202, a selection token, the distinct books and an initial `index` object. Use the token as the `X-Library` header with `GET /api/index` to follow the job. Keep one FastAPI worker. The graph is built from released facts after the last vector write.

- `stored` counts verified entries out of `total`. It includes previously persisted rows (`existing`) and newly written rows (`written`). Progress reaches 100% after the graph is ready.
- `inputs` counts the texts in embedding responses for this upload. `tokens` sums the provider's returned total token counts. A missing usage report yields null. Neither value includes subsequent searches, retries without a response or answer generation.
- The storage key stays specific to the document revision and source. Repeated source texts use an exact match in the same model table. Reusing an existing embedding for another cell still produces a distinct, traceable source row.
- A failed upload can be retried with the same files. Completed batches survive restarts. Any response lost or interrupted before a successful database write may have to be requested again. Re-uploading a fully indexed document uses zero new embedding tokens. Session progress is temporary.
- Local 512-dimensional vectors remain separate. Previously uploaded documents need one new upload to populate their OpenAI indexes. Upload only documents you intend to send for paid embedding.

The legacy Gradio launcher `start-statistical-chat.cmd` also accepts validated JSON exports. The terminal `start-statistical.cmd` retains PDF and ZIP support and its sample fallback. The production application runs React and FastAPI independently of Gradio.

## Arithmetic on verified observations

Use two compatible observations or a single annual series. The assistant computes from released numeric cells with decimal arithmetic and retains the source page and cell IDs. Optional answer generation only receives the computed values.

| Question | Calculation |
| --- | --- |
| اجمع الصادرات والواردات في ٢٠٢٤ | Sum of the two values |
| متوسط الصادرات من ٢٠٢٢ إلى ٢٠٢٤ | Arithmetic mean over all three years |
| اطرح الواردات من الصادرات في ٢٠٢٤ | Exports minus imports |
| اقسم الواردات على الصادرات في ٢٠٢٤ | Imports divided by exports |
| كم نسبة الواردات من الصادرات في ٢٠٢٤؟ | Imports divided by exports, multiplied by 100 |
| كم حصة الواردات من مجموع الصادرات والواردات في ٢٠٢٤؟ | Imports as a percentage of the sum |
| شكثر هبطت الصادرات في ٢٠٢٣؟ | Signed change and growth rate against 2022 |

Explicit subtraction and division follow the requested order. Ordinary growth uses the earlier year as the baseline. Zero denominators do not produce a numeric quotient. For a non-positive baseline the PDF engine omits the growth rate. Percentage differences use percentage points and adding percentages is blocked. A sum or average is a numerical calculation on the requested cells, so check that the categories are additive and the observations are suitable for an unweighted average.

## Multiple operations in one question

Ask **كم مجموع الصادرات والواردات في ٢٠٢٤ وشو الفرق بينهم وكم نسبة كل واحد من المجموع؟**. The assistant resolves the two cells once, keeps their order for subtraction and uses their unrounded sum as the denominator for both shares.

| Example | Interpretation |
| --- | --- |
| كم المجموع والمتوسط والفرق بينهم؟ | Use the two observations in the current session |
| كم ارتفعت الصادرات وكم انخفضت الواردات في ٢٠٢٤؟ | Compare each series with 2023 and report its actual direction |
| احسب مجموع الصادرات لآخر ثلاث سنوات ونسبة نموها | Use the latest three consecutive calendar years of that series and measure growth from the first to the last |
| اجمع الصادرات والواردات في ٢٠٢٤ وكم نسبة الواردات من المجموع؟ | Calculate imports as a share of the combined total |

The terminal, Gradio, and `retrieve()` use the same planner. The response has `query.intent = "multi"`, an ordered `analysis.results` list and deduplicated `analysis.rows`. Each result retains its own rows and one-based `source_indices` into the response's `sources` list. In a shares result, `shares` follows the same order as its rows. The response cites each table and page once.

When a clause lacks compatible evidence or a denominator is zero, the response explains the problem alongside the verified results. Unresolved questions never use vector suggestions for arithmetic. A partial answer does not become conversation context. Optional OpenAI wording uses one request for the complete result and is skipped for partial, ambiguous or conflicting evidence.

## Direct comparisons

Ask a comparison as the first question in Gradio, the terminal or Python. Both direct questions and follow-ups use the same dimension checks, arithmetic and cell citations.

| Question | Requested result |
| --- | --- |
| شو الفرق بين الصادرات والواردات في ٢٠٢٤؟ | Exports minus imports in the same year |
| قارن الصادرات بين السعودية والإمارات عام ٢٠٢٤ | Exports for the two countries, if both totals are available |
| قارن حيوانات حية بين السعودية والإمارات عام ٢٠٢٤ | The same product for both countries in the sample trade book |
| شو الفرق بين الصادرات في ٢٠٢٣ و٢٠٢٤؟ | Change from 2023 to 2024 |
| أيهما أعلى، الصادرات أم الواردات في ٢٠٢٤؟ | The higher value or both items if tied |

The assistant looks for one pair of released cells in a single book and table for country and indicator comparisons. If the question omits the year, it uses the last verified year in the session or the only shared year. It asks for a year when several are possible. Specify a product if the table gives product rows instead of a total. Questions that change more than one dimension need clarification. The order of the two names sets the subtraction order. Year comparisons use chronological order.

## Conversational follow-ups

Ask **شكثر كانت الصادرات في ٢٠٢٤؟** then **و٢٠٢٣؟** and **وش الفرق بينهم؟**. The second turn looks up the same annual series in the same book. The third compares the two verified years. **والسنة اللي قبلها؟** moves back one year. **والواردات؟** switches to imports for the last year if the book recognizes that indicator. The trade shorthand for exports and imports expands to merchandise trade only when the book has a unique matching heading.

Gradio and the interactive terminal hold a separate in-memory focus per session. It contains the current selection and up to two released fact IDs from the same book. Each new answer uses the current evidence and its own citations. Missing years leave the last verified reference intact. Ambiguous results, graph conflicts and suggestions cannot establish a reference. A year alone without context prompts for the indicator.

**شو الفرق بينهم؟** and **قارنهم** use the two most recent verified observations. The response exposes the chosen dimension in `analysis.axis`.

| Questions before asking for the difference | Axis | Calculation |
| --- | --- | --- |
| الصادرات ٢٠٢٤ ثم و٢٠٢٣؟ | `year` | Later year minus earlier year, with annual change where defined |
| الصادرات ٢٠٢٤ ثم والواردات؟ | `indicator` | Exports minus imports for 2024 |
| حيوانات حية السعودية ٢٠٢٤ ثم والإمارات؟ | `country` | Saudi Arabia minus the UAE for the same product and year |

For countries and indicators the answer follows question order, shows both source cells and reports a signed difference. Percentage values use percentage points. A short country name can refer to a row or a column. Arabic and English CLDR country names and common Gulf abbreviations are supported. The first question must identify one released observation. Give the product or measure if a country has several entries.

The assistant requires the same table for cross-sectional comparisons and the same annual series for changes over time. It requests clarification if multiple dimensions change and withholds arithmetic if values have different currencies, units or scales. It does not convert units or infer a country from a currency.

For Python callers, create one `Conversation` per user session. Omitting it keeps individual requests independent.

```python
from realknowledgehub_rag.conversation import Conversation
from realknowledgehub_rag.retrieval import retrieve

async def example(book, folder):
    session = Conversation()
    for question in ("شكثر كانت الصادرات في ٢٠٢٤؟", "و٢٠٢٣؟", "وش الفرق بينهم؟"):
        result = await retrieve(book, folder, question, conversation=session)
        print(result["answer"])
    session.clear()
```

The response keeps the user's text in `query.original` and adds `query.resolved` for completed follow-ups. Resolution runs locally. Optional OpenAI features receive the completed query where relevant and never receive the chat transcript.

## Direct PDF input

The Gradio uploader and the command line share the same PDF reader. For raw PDFs, supply `--config` at launch or create a private `pdf.config.json` in the project root. A relative model directory is resolved from that file.

```json
{
  "version": 1,
  "local": {
    "modelDirectory": "models",
    "modelRevision": "arabic-onnx-v1",
    "onnxProvider": "CPUExecutionProvider"
  }
}
```

Reuse a trusted S3dyeh model directory with `layout.onnx`, `layout.yml`, `detection.onnx`, `recognition.onnx` and `recognition.yml`. The local configuration and model weights stay outside version control. Pre-ingestion JSON and parsed ZIP files need no local models.

For Terra review, add `"terra": {"enabled": true}` to the RAG `pdf.config.json` and set `OPENAI_API_KEY` in the RAG `.env` or launching environment. Direct PDF input first runs local extraction. If a page still contains a table, chart or formula that needs review, the RAG sends its full visible page once to OpenAI, along with the coordinates of the remaining targets. Review candidates stay outside released statistical evidence and retrieval.

## File processing report

After loading a book, expand **استخدام المعالجة لكل ملف** in Gradio or inspect `book.usage` in Python. Retrieval includes `file_usage` when at least one selected book has processing metrics. Older exports can lack metrics. The report describes the original extraction and evidence preparation, excluding later embeddings and chat requests. Auto starts each page at Flash and can advance to Basic, Standard and Advanced. The PDF library decides when to use local layout, OCR and optional Terra review. The report shows the final tier counts and the path for each page.

## Local data and migration

The default workspace belongs to this checkout. To reuse an existing default index, close any writers and copy the entire original `rag_storage_statistics` into the new project **before first use**. Keep the original intact. The folder may contain private text, vectors, graphs and SQLite decisions. Copying only a vector file omits source records and review state. A custom `--index` directory uses a path-specific workspace and changing its path may require reindexing. Do not point both running applications at the same directory.

For optional OpenAI features, create a private `.env` from `.env.example` in this directory or set the environment variables yourself. The local mode needs no key. No credentials are imported from other projects.

## Graph retrieval across books

Select multiple trusted JSON exports or parsed ZIPs in the same Gradio upload. Leave **ربط المؤشرات والجداول بين الكتب عبر LightRAG** on. The selection replaces the sample. The OpenAI options are independent and off by default. A new selection clears conversation history and resets all cloud options.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m realknowledgehub_rag.retrieval 'first.pre_ingestion.json' --also 'second.pre_ingestion.json' --query 'الصادرات السلعية ٢٠٢٤' --limit 10
```

Repeat `--also` to add more books. The first book with a resolved result supplies the primary answer. When none resolves, suggestions take priority over text context. Single-book direct calculations still bypass indexing. Graph retrieval opens LightRAG's NetworkX storage directly in the existing collection workspace, using released cells as starting points. It does not initialize the parser or any vector stores. Use `--no-graph` or `graph=False` for a comparison with ordinary retrieval.

The bridge imports directed series, continuation and calculation relationships from S3dyeh into LightRAG's NetworkX store. The local traversal follows previous and next years, series, components and totals, numerators, denominators and ratios. It also connects matching indicator labels with compatible measures, headings, units, currency, scale and available demographic qualifiers. A matching indicator can lead to a checked breakdown in another book. Year constraints apply to the returned neighbors. Generic totals, missing units and nonmatching labels do not establish cross-book identity. Label matches are review aids. They cannot prove that two publishers use identical definitions.

Each selection has its own local GraphML workspace keyed by book revisions, graph data and matching policy. Supply the source books again to use it. Text indexes remain per book. By default, graph import and traversal run locally. Enabling cloud search can index each book searched. Check permission for all selected files.

Inspect `graph.related` for each linked cell, its book, the seed ID, relationship and optional intermediate ID (`via`). `graph.total_related` counts neighbors before the display limit. The answer cites linked sources separately. A same-period value conflict between matched indicators sets `answer_status` to `conflict` and suppresses model drafting. Only reviewed and approved semantic links can combine observations across books.

## Semantic indicator links

With two or more books selected, enable **اقتراح مؤشرات متكافئة بين الكتب عبر OpenAI** and keep graph retrieval on. This feature uses the existing `OPENAI_API_KEY`. The text-search and answer-generation checkboxes can stay off. A question about `الصادرات السلعية` can then surface a related observation labeled `صادرات السلع`.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m realknowledgehub_rag.retrieval 'first.pre_ingestion.json' --also 'second.pre_ingestion.json' --semantic-links --query 'الصادرات السلعية ٢٠٢٤'
```

Python callers can pass `semantic_links=True` to `retrieve`. Only normalized subject labels of eligible observations are embedded by this feature. It does not submit cell values, filenames, page references or questions. Labels themselves may contain sensitive text. The first run may incur API charges. Label vectors are cached by model, dimension and text hash in `indicator_vectors.sqlite3` under the selected index directory. Keep the cache private. Disabling discovery still allows saved approvals with graph retrieval enabled.

The matcher reuses the exact linker's unit, currency, scale, measure, heading and demographic checks. It also checks numeric qualifiers and selected opposing terms such as imports and exports. It compares distinct names per book, combining available Arabic and English label vectors. A pair must be each other's closest available match, with cosine similarity of at least 0.72 and a lead of at least 0.05 over each runner-up. These are conservative starting settings, not a calibrated probability of equivalence.

Inspect `graph.related` entries with `relation="semantic_indicator"`, `similarity`, `review_id` and `review_status`. Generic names, ambiguous matches and incompatible metadata can leave a genuine synonym unlinked.

## Review and calculate across books

1. Select the books together. Keep LightRAG enabled. To generate new proposals, enable semantic indicator matching. To revisit saved proposals, leave it off.
2. Open **مراجعة الروابط الدلالية** and press **عرض الروابط وتحديثها**. Choose a pair. Check the names, years, values, units, book, table and PDF page. The panel flags years with conflicting values.
3. **اعتماد الرابط** approves the complete pair of series. **رفض الرابط** hides the semantic match and excludes it from calculations. **إعادة للمراجعة** restores the pending state. Any decision can be changed. Re-run earlier questions to apply the new decision.
4. Ask using either indicator's exact name. For example, if the first book contains 100 in 2022 and 120 in 2023, and the second contains 120 in 2023 and 150 in 2024, `نمو الصادرات السلعية من 2022 إلى 2024` yields 50% growth and `مجموع الصادرات السلعية من 2022 إلى 2024` yields 370.

The local SQLite file `indicator_reviews.sqlite3` is stored under the selected index directory, by default `rag_storage_statistics`. Decisions are shared by sessions using this directory and bound to the selected book and evidence revisions. Reordering uploads does not change them. Revised evidence needs review again. A stale tab must refresh before overwriting a newer decision.

The annual engine supports growth, comparison, sum, arithmetic mean and ranking. It uses direct approvals only, without following chains. Equal values for the same year count once, retaining both citations. Conflicting values in a requested year block the calculation and model response. Requested years must be present. The existing percentage and zero-baseline rules apply. Responses include `analysis.review_ids`, the deduplicated `analysis.rows` when successful and `analysis.evidence` for provenance. Disable graph retrieval to restrict calculations to one book.

## OpenAI semantic search

Set `OPENAI_API_KEY` in a private `.env` in this checkout or export it in the launching environment. Never commit the key. Enable **البحث الدلالي عبر OpenAI** before asking a question, or run the following command.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m realknowledgehub_rag.retrieval '..\output\trade-retrieval\trade.pre_ingestion.json' --embedding openai --query 'السلع المباعة للخارج في ٢٠٢٤'
```

The first indexing run sends released records, including numeric values and text, to the [OpenAI embeddings API](https://developers.openai.com/api/docs/guides/embeddings) using `text-embedding-3-small`. Only enable it for content you may transmit. API usage can incur charges. The vectors have 1,536 dimensions and a separate workspace for each revision. Repeated searches reuse the index and submit the query. Missing credentials or failed requests do not silently switch providers. Exact single queries bypass vector indexing and query embeddings, including when semantic search is selected.

## Optional OpenAI answers with source pages

Enable **صياغة الإجابة عبر OpenAI مع المصادر** in Gradio, pass `--llm` in the terminal or call `retrieve(book, folder, question, llm=True)`. To use the local index with OpenAI wording, leave semantic search off.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m realknowledgehub_rag.retrieval '..\output\trade-retrieval\trade.pre_ingestion.json' --llm --query 'نمو الصادرات السلعية من 2023 إلى 2024'
```

The answer step uses the same private `OPENAI_API_KEY` as embeddings. It defaults to `gpt-4.1-mini`. To change it set `OPENAI_ANSWER_MODEL` in the checkout's ignored `.env` to an OpenAI model supporting [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

For a unique numeric hit or a resolved annual operation, the application sends only the current question, operation and selected answer fields to the Responses API with `store=False`. API charges may apply. It keeps history, file names and source references local. Enabling semantic search separately also sends indexable text and search queries. The model supplies connecting phrases for each required field. The application checks these phrases and inserts figures, years, units, title or filename, table and physical PDF page locally. A citation refers to the supplied PDF or excerpt. Review the source rows when the interpretation matters.

JSON output includes `answer`, `answer_status` and `sources` with page numbers, table references, source IDs and original citations. A successful model response adds `answer_model`. The status is `local` when generation is disabled, `openai` on success, `insufficient` when evidence is ambiguous or missing, and `fallback` when the request or validation fails. Suggestions and excerpts do not trigger generation.

## Annual statistics

Ask about one named series. For example, try `نمو الصادرات السلعية من 2023 إلى 2024`, `قارن الواردات السلعية 2023 و2024`, `رتب الصادرات السلعية`, `مجموع الواردات السلعية 2023 و2024` or `average merchandise imports 2021 to 2024`. The `analysis` response contains the individual source rows and the operation. Rankings cover years of one indicator. A single year for growth or comparison implies the preceding year. Differences are chronological, with the earliest selected year as the baseline. A nonpositive baseline suppresses relative growth. Percentages use percentage-point differences. Sums and arithmetic means use explicit years, with inclusive ranges for `to` and `إلى`. Use sums only with additive measures. Percentage sums are rejected.

The engine requires a S3dyeh export with annual `analytics` and holds other dimensions fixed. S3dyeh PDF computes comparisons and ranks for the selected years. Gradio and the terminal use the same query handler. Optional answer generation runs after the calculation. Index-only and interactive terminal runs still open the index at startup. Ambiguous or incomplete selections never use suggestions for arithmetic. Re-export older books if necessary. The chat exposes the source cells and JSON behind the latest response.

## Terminal example

```powershell
.\start-statistical.cmd 'C:\books\trade.pre_ingestion.json'
```

Try `الصادرات السلعية ٢٠٢٤` or `Merchandise Exports 2024`. Ask multiple questions in one session and press Enter on an empty line to exit. The trade excerpt reports 25,054 million OMR on its PDF page 4. Page references are relative to the supplied document. In the original yearbook the same observation is on PDF page 176.

## Command line

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python -X utf8 -m realknowledgehub_rag.retrieval 'C:\books\trade.pre_ingestion.json' --query 'الصادرات السلعية ٢٠٢٤' --limit 3 --output hits.json
& $python -X utf8 -m realknowledgehub_rag.retrieval 'C:\books\parsed.zip' --interactive
& $python -X utf8 -m realknowledgehub_rag.retrieval 'C:\books\book2025.pdf' --config 'C:\books\config.json' --pages 176,211 --query 'Merchandise Exports 2024'
```

- The fastest input is a `realsoft.pre_ingestion` 1.0 JSON export with numeric facts and `embedding_text` enabled. A S3dyeh parse ZIP rebuilds the evidence without reading the PDF again.
- Direct PDF input uses per-page automatic routing, automatic OCR and style preservation. Use your S3dyeh config pointing to the installed ONNX models. Only PDF input accepts `--pages`.
- Use `--index` to change the default `rag_storage_statistics` folder. LightRAG stores text and vectors locally in a workspace scoped to the book revision, embedding backend and storage directory. Existing indexes in the checkout's default folder are reused. Older custom folders need a one-time rebuild, which can incur OpenAI charges if enabled. Keep indexes private and supply the source again to rebuild the structured lookup and graph links. Prefer JSON for repeated use.
- With no query the command indexes the book. `--output` creates a new JSON file and refuses to overwrite an existing one. Use `--query` for machine-readable search results. Interactive questions print to the console.

## Reading a result

| Field | Interpretation |
| --- | --- |
| `matching_cells` | Number of matching observations before applying the display limit. Check for multiple plausible series. |
| `facts` | Matches from S3dyeh's cell search. Inspect subject, period, original value, scale, unit and any provisional or revised status. |
| `previous_year` | Available when the source graph links one eligible prior observation. The change, if present, uses normalized units. |
| `suggestions` | Possible matches for broader wording when there is no direct hit. Verify them against the table before using a number. |
| `passages` | For exact cells, the runner uses PDF search and local lexical context. For unresolved questions, vector retrieval supplies nearby text. Context can refer to other series or years. |

A numeric record covers one eligible cell, with local section and row context. The adapter skips withheld rows, excluded cells, period labels identified by the graph, and document title prefixes. It does not interpret figures. Source pages are one-based. LightRAG `page_idx` and the structured `row` and `column` are zero-based. The displayed row and column start at one. The local runner rejects records over 8,192 UTF-8 bytes to avoid splitting an observation.

Currency and percentage cues constrain numeric matches for supported labels. The search does not convert currencies or guarantee a unique answer. Broader questions may return several candidates.

## Python integration

```python
import asyncio
from pathlib import Path
from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.retrieval import retrieve

book = StatisticalBook.read("trade.pre_ingestion.json")
# With an existing S3dyeh ParseResult, use the next line instead.
# book = StatisticalBook.from_evidence(parsed.pre_ingest(), "report.pdf")
hits = asyncio.run(retrieve(book, Path("rag_storage_statistics"), "الصادرات السلعية ٢٠٢٤"))
for cell in hits["facts"]:
    print(cell["value"], cell.get("unit"), cell["citation"])
    print(book.related_facts(cell["source_id"], "previous_year"))
```

```python
second = StatisticalBook.read("second.pre_ingestion.json")
hits = asyncio.run(retrieve([book, second], Path("rag_storage_statistics"), "Merchandise Exports 2024"))
for link in hits["graph"]["related"]:
    print(link["relation"], link["book"]["file"], link["cell"]["source_page"])
```

Use `book.search_facts(query)` for structured lookup alone. For explicit vector ingestion, use a dedicated LightRAG instance per revision and embedding backend.

```python
from realknowledgehub_rag.retrieval import local_rag, search

async def lookup(book, question):
    rag = local_rag(Path("rag_storage_statistics"), book)
    try:
        await book.insert(rag)
        return await search(rag, book, question)
    finally:
        await rag.finalize_storages()
```

## Tests

```powershell
uv sync --locked --extra test
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
```

Tests use temporary workspaces and mock OpenAI requests.
# rag
