# 08-企业知识库RAG（完整代码版）

**施工阶段**：阶段 7（依赖 03）

文档入库→本地向量→BM25+向量双路 RRF 融合检索。rag/__init__.py 同样放最后。

> 本章每份代码都是完整整份文件（非片段），路径为 procure-agent-harness 里的实际路径，并通过 Python 编译验证。
> 若同一文件在多个章节出现，只在首次出现的章节贴完整代码，其余位置只给引用。
> 复制 .md 文件（AGENTS.md/SKILL.md 等）时必须从代码块源码里整段复制——从渲染后的视图复制会吞掉内层 ``` 围栏行。
> 编写顺序 = 下面文件顺序。**按 03 章到本章的顺序依次完成各文件**——中途报 ModuleNotFoundError 说明前面的文件还没创建。

## 本章文件清单

| 序号 | 路径 | 获取方式 | 说明 |
|---|---|---|---|---|
| 1 | `src/agent/rag/models.py` | A | 数据模型 |
| 2 | `src/agent/rag/config.py` | A | RAG 参数 |
| 3 | `src/agent/rag/loaders.py` | A | 文档加载（md/pdf/docx/txt） |
| 4 | `src/agent/rag/chunker.py` | A | 文档切块 |
| 5 | `src/agent/rag/embeddings.py` | A | 向量化（fastembed 本地 bge-small-zh） |
| 6 | `src/agent/rag/store.py` | A | 向量+分块存 MongoDB |
| 7 | `src/agent/rag/retriever.py` | A | BM25+向量双路检索 RRF 融合 |
| 8 | `src/agent/rag/service.py` | A | 对外服务门面 |
| 9 | `src/agent/rag/__init__.py` | A | 包初始化（最后创建） |

---

## <a id="f-1"></a> [⬇](#f-2) 文件 1/9：`agent-service/src/agent/rag/models.py`

**获取方式** A｜**作用** 数据模型

```python
"""RAG 核心数据模型（纯标准库 dataclass）。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Optional


SUPPORTED_CATEGORIES = (
    "policy",     # 采购制度 / 审批规范
    "sop",        # 标准作业流程
    "contract",   # 供应商合同 / 协议条款
    "spec",       # 零部件技术规格书 / 质检标准
    "manual",     # 维修 / 选型 / 操作手册
    "general",    # 通用知识文档
)


@dataclass
class ParsedSection:
    """文档解析后的逻辑段落/章节。"""

    content: str
    section_path: str = ""
    page: Optional[int] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class DocumentRecord:
    """知识库文档元数据记录。"""

    doc_id: str
    filename: str
    file_ext: str
    file_hash: str
    file_size: int
    category: str = "general"
    scope: str = "shared"       # "shared" 或 "user:<user_id>"
    owner_id: str = "default_user"
    chunk_count: int = 0
    status: str = "indexed"     # "indexed" | "failed"
    embedding_model: str = ""
    embedding_mode: str = "bm25"
    description: str = ""
    stored_path: str = ""
    created_at: str = ""
    updated_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocumentRecord":
        payload = {k: v for k, v in data.items() if k != "_id"}
        return cls(**payload)


@dataclass
class ChunkRecord:
    """文档切片记录（含可选向量）。"""

    chunk_id: str
    doc_id: str
    chunk_index: int
    content: str
    filename: str
    section_path: str = ""
    page: Optional[int] = None
    category: str = "general"
    scope: str = "shared"
    owner_id: str = "default_user"
    char_count: int = 0
    embedding: Optional[list[float]] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def searchable_text(self) -> str:
        """拼接标题与正文，用于向量化与 BM25 索引。"""
        parts = []
        if self.filename:
            parts.append(self.filename)
        if self.section_path:
            parts.append(self.section_path)
        parts.append(self.content)
        return "\n".join(parts)

    def to_dict(self, include_embedding: bool = True) -> dict[str, Any]:
        data = asdict(self)
        if not include_embedding:
            data.pop("embedding", None)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChunkRecord":
        payload = {k: v for k, v in data.items() if k != "_id"}
        return cls(**payload)


@dataclass
class SearchHit:
    """混合检索单条命中结果。"""

    chunk: ChunkRecord
    score: float
    rank: int
    vector_score: Optional[float] = None
    bm25_score: Optional[float] = None
    citation: str = ""

    def format_citation(self) -> str:
        if self.citation:
            return self.citation
        loc_parts = []
        if self.chunk.section_path:
            loc_parts.append(f"§{self.chunk.section_path}")
        if self.chunk.page is not None:
            loc_parts.append(f"p.{self.chunk.page}")
        loc = f" ({', '.join(loc_parts)})" if loc_parts else ""
        return f"[KB-{self.rank}] {self.chunk.filename}{loc}"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "citation": self.format_citation(),
            "score": round(self.score, 6),
            "vector_score": round(self.vector_score, 4) if self.vector_score is not None else None,
            "bm25_score": round(self.bm25_score, 4) if self.bm25_score is not None else None,
            "doc_id": self.chunk.doc_id,
            "chunk_id": self.chunk.chunk_id,
            "chunk_index": self.chunk.chunk_index,
            "filename": self.chunk.filename,
            "category": self.chunk.category,
            "section_path": self.chunk.section_path,
            "page": self.chunk.page,
            "content": self.chunk.content,
        }


@dataclass
class IngestResult:
    """文档入库返回结果。"""

    document: DocumentRecord
    status: str                  # "created" | "duplicate" | "replaced"
    chunks_indexed: int
    embedding_mode: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "chunks_indexed": self.chunks_indexed,
            "embedding_mode": self.embedding_mode,
            "document": self.document.to_dict(),
        }
```

---

## <a id="f-2"></a> [⬇](#f-3) 文件 2/9：`agent-service/src/agent/rag/config.py`

**获取方式** A｜**作用** RAG 参数

```python
"""RAG 核心配置（环境变量驱动，支持本地向量 / 在线兼容 API / 纯 BM25 降级）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _env_str(name: str, default: str) -> str:
    val = os.getenv(name)
    return val.strip() if val is not None and val.strip() != "" else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class RAGConfig:
    """企业知识库 RAG 配置项。"""

    enabled: bool = True
    # local (fastembed) | openai_compat | none
    embedding_provider: str = "local"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_api_base: str = ""
    embedding_api_key: str = ""
    embedding_cache_dir: str = ""
    embedding_timeout: float = 30.0
    embedding_batch_size: int = 32

    # 切分参数（字符粒度，兼容中英文）
    chunk_size: int = 600
    chunk_overlap: int = 100
    min_chunk_size: int = 20

    # 检索与混合排序参数
    default_top_k: int = 5
    max_top_k: int = 20
    vector_weight: float = 0.6
    bm25_weight: float = 0.4
    rrf_k: int = 60
    min_vector_similarity: float = 0.25
    min_bm25_score: float = 0.05

    # 存储配置（复用现有 MongoDB）
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "procure_agent"
    docs_collection: str = "rag_documents"
    chunks_collection: str = "rag_chunks"
    upload_dir: str = str(PROJECT_ROOT / "data" / "rag_uploads")
    max_file_size_mb: int = 20

    @classmethod
    def from_env(cls) -> "RAGConfig":
        default_cache = str(PROJECT_ROOT / "data" / "rag_cache")
        return cls(
            enabled=_env_bool("RAG_ENABLED", True),
            embedding_provider=_env_str("RAG_EMBEDDING_PROVIDER", "local").lower(),
            embedding_model=_env_str("RAG_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5"),
            embedding_api_base=_env_str("RAG_EMBEDDING_API_BASE", ""),
            embedding_api_key=_env_str("RAG_EMBEDDING_API_KEY", ""),
            embedding_cache_dir=_env_str("RAG_EMBEDDING_CACHE_DIR", default_cache),
            embedding_timeout=_env_float("RAG_EMBEDDING_TIMEOUT", 30.0),
            embedding_batch_size=max(1, _env_int("RAG_EMBEDDING_BATCH_SIZE", 32)),
            chunk_size=max(100, _env_int("RAG_CHUNK_SIZE", 600)),
            chunk_overlap=max(0, _env_int("RAG_CHUNK_OVERLAP", 100)),
            min_chunk_size=max(1, _env_int("RAG_MIN_CHUNK_SIZE", 20)),
            default_top_k=max(1, _env_int("RAG_TOP_K", 5)),
            max_top_k=max(1, _env_int("RAG_MAX_TOP_K", 20)),
            vector_weight=max(0.0, _env_float("RAG_VECTOR_WEIGHT", 0.6)),
            bm25_weight=max(0.0, _env_float("RAG_BM25_WEIGHT", 0.4)),
            rrf_k=max(1, _env_int("RAG_RRF_K", 60)),
            min_vector_similarity=_env_float("RAG_MIN_VECTOR_SIMILARITY", 0.25),
            min_bm25_score=_env_float("RAG_MIN_BM25_SCORE", 0.05),
            mongodb_uri=_env_str("MONGODB_URI", "mongodb://localhost:27017"),
            mongodb_db_name=_env_str("MONGODB_DB_NAME", "procure_agent"),
            docs_collection=_env_str("RAG_DOCS_COLLECTION", "rag_documents"),
            chunks_collection=_env_str("RAG_CHUNKS_COLLECTION", "rag_chunks"),
            upload_dir=_env_str("RAG_UPLOAD_DIR", str(PROJECT_ROOT / "data" / "rag_uploads")),
            max_file_size_mb=max(1, _env_int("RAG_MAX_FILE_SIZE_MB", 20)),
        )


try:
    from .. import env_utils as _env_utils  # noqa: F401
except Exception:
    pass

DEFAULT_RAG_CONFIG = RAGConfig.from_env()
```

---

## <a id="f-3"></a> [⬇](#f-4) 文件 3/9：`agent-service/src/agent/rag/loaders.py`

**获取方式** A｜**作用** 文档加载（md/pdf/docx/txt）

````python
"""多格式文档解析器：支持 Markdown (.md/.markdown)、纯文本 (.txt)、PDF (.pdf)、Word (.docx)。"""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import List

from .models import ParsedSection

SUPPORTED_EXTENSIONS = {".md", ".markdown", ".txt", ".pdf", ".docx"}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def is_supported_filename(filename: str) -> bool:
    return Path(filename).suffix.lower() in SUPPORTED_EXTENSIONS


def decode_text_bytes(data: bytes) -> str:
    """自动兼容 UTF-8 / UTF-8-BOM / GB18030 中文编码。"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_markdown(text: str) -> List[ParsedSection]:
    """按标题层级切分 Markdown，保留每个段落对应的标题面包屑（H1 > H2 > H3）。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    heading_stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    sections: list[ParsedSection] = []
    in_code_block = False

    def flush() -> None:
        content = _clean_text("\n".join(buffer))
        buffer.clear()
        if not content:
            return
        section_path = " > ".join(title for _, title in heading_stack)
        sections.append(ParsedSection(content=content, section_path=section_path))

    for line in lines:
        if _FENCE_RE.match(line):
            in_code_block = not in_code_block
            buffer.append(line)
            continue

        if not in_code_block:
            match = _HEADING_RE.match(line)
            if match:
                flush()
                level = len(match.group(1))
                title = match.group(2).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                if title:
                    heading_stack.append((level, title))
                continue

        buffer.append(line)

    flush()
    if not sections and text.strip():
        sections.append(ParsedSection(content=_clean_text(text)))
    return sections


def parse_txt(text: str) -> List[ParsedSection]:
    cleaned = _clean_text(text)
    if not cleaned:
        return []
    return [ParsedSection(content=cleaned)]


def parse_pdf(data: bytes) -> List[ParsedSection]:
    """逐页解析 PDF，保留页码元数据。"""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "解析 PDF 需要安装 pypdf：pip install pypdf"
        ) from exc

    reader = PdfReader(io.BytesIO(data))
    sections: list[ParsedSection] = []
    for idx, page in enumerate(reader.pages):
        raw_text = page.extract_text() or ""
        cleaned = _clean_text(raw_text)
        if not cleaned:
            continue
        sections.append(
            ParsedSection(
                content=cleaned,
                section_path=f"第 {idx + 1} 页",
                page=idx + 1,
            )
        )
    return sections


def _table_to_markdown(table) -> str:
    rows: list[list[str]] = []
    for row in table.rows:
        cells = [
            re.sub(r"\s+", " ", (cell.text or "").strip()).replace("|", "\\|")
            for cell in row.cells
        ]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]
    return "\n".join([header, sep, *body])


def parse_docx(data: bytes) -> List[ParsedSection]:
    """按正文顺序解析 Word (.docx)，保留标题层级并将表格转为 Markdown 表格。"""
    try:
        from docx import Document
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise RuntimeError(
            "解析 Word 文档需要安装 python-docx：pip install python-docx"
        ) from exc

    doc = Document(io.BytesIO(data))
    heading_stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    sections: list[ParsedSection] = []

    def flush() -> None:
        content = _clean_text("\n\n".join(buffer))
        buffer.clear()
        if not content:
            return
        section_path = " > ".join(title for _, title in heading_stack)
        sections.append(ParsedSection(content=content, section_path=section_path))

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = (para.text or "").strip()
            if not text:
                continue
            style_name = (para.style.name or "") if para.style else ""
            heading_match = re.match(r"^(?:Heading|标题)\s*(\d+)$", style_name, re.IGNORECASE)
            if heading_match:
                flush()
                level = int(heading_match.group(1))
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, text))
            else:
                buffer.append(text)
        elif isinstance(child, CT_Tbl):
            md_table = _table_to_markdown(Table(child, doc))
            if md_table:
                buffer.append(md_table)

    flush()
    return sections


def load_document_bytes(data: bytes, filename: str) -> List[ParsedSection]:
    """统一入口：按扩展名解析文档字节流。"""
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"不支持的文件格式 '{ext}'，当前支持: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )
    if ext in {".md", ".markdown"}:
        return parse_markdown(decode_text_bytes(data))
    if ext == ".txt":
        return parse_txt(decode_text_bytes(data))
    if ext == ".pdf":
        return parse_pdf(data)
    if ext == ".docx":
        return parse_docx(data)
    raise ValueError(f"不支持的文件格式: {ext}")


def load_document_file(path: str | Path) -> List[ParsedSection]:
    file_path = Path(path)
    return load_document_bytes(file_path.read_bytes(), file_path.name)
````

---

## <a id="f-4"></a> [⬇](#f-5) 文件 4/9：`agent-service/src/agent/rag/chunker.py`

**获取方式** A｜**作用** 文档切块

```python
"""结构感知文本切分器（兼顾中英文段落、表格与句子边界）。"""
from __future__ import annotations

import re
from typing import List, Sequence

from .models import ChunkRecord, ParsedSection

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；!?\.])\s+|\n+")


class StructureAwareChunker:
    """将解析后的逻辑章节切分为带滑窗重叠的 ChunkRecord。"""

    def __init__(
        self,
        chunk_size: int = 600,
        chunk_overlap: int = 100,
        min_chunk_size: int = 20,
    ):
        self.chunk_size = max(100, int(chunk_size))
        self.chunk_overlap = max(0, min(int(chunk_overlap), self.chunk_size // 2))
        self.min_chunk_size = max(1, int(min_chunk_size))

    def split_text(self, text: str) -> List[str]:
        cleaned = (text or "").strip()
        if not cleaned:
            return []
        if len(cleaned) <= self.chunk_size:
            return [cleaned]

        paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
        units: list[str] = []
        for para in paragraphs:
            if len(para) <= self.chunk_size:
                units.append(para)
            else:
                units.extend(self._split_large_paragraph(para))

        chunks: list[str] = []
        current = ""

        for unit in units:
            sep = "\n\n" if current else ""
            if current and len(current) + len(sep) + len(unit) > self.chunk_size:
                chunks.append(current.strip())
                overlap_text = self._extract_overlap(current)
                if overlap_text and len(overlap_text) + 1 + len(unit) <= self.chunk_size:
                    current = f"{overlap_text}\n{unit}"
                else:
                    current = unit
            else:
                current = f"{current}{sep}{unit}" if current else unit

        if current.strip():
            chunks.append(current.strip())

        # 若最后一块过短且有前一块，合并避免碎片
        if len(chunks) >= 2 and len(chunks[-1]) < self.min_chunk_size:
            if len(chunks[-2]) + 2 + len(chunks[-1]) <= int(self.chunk_size * 1.3):
                chunks[-2] = f"{chunks[-2]}\n\n{chunks[-1]}"
                chunks.pop()

        return chunks

    def _split_large_paragraph(self, para: str) -> List[str]:
        parts = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para) if s.strip()]
        if len(parts) <= 1:
            return self._hard_slice(para)

        out: list[str] = []
        buf = ""
        for part in parts:
            if len(part) > self.chunk_size:
                if buf:
                    out.append(buf)
                    buf = ""
                out.extend(self._hard_slice(part))
                continue
            sep = "\n" if buf else ""
            if buf and len(buf) + len(sep) + len(part) > self.chunk_size:
                out.append(buf)
                buf = part
            else:
                buf = f"{buf}{sep}{part}" if buf else part
        if buf:
            out.append(buf)
        return out

    def _hard_slice(self, text: str) -> List[str]:
        step = max(1, self.chunk_size - self.chunk_overlap)
        slices: list[str] = []
        start = 0
        n = len(text)
        while start < n:
            end = min(n, start + self.chunk_size)
            piece = text[start:end].strip()
            if piece:
                slices.append(piece)
            if end >= n:
                break
            start += step
        return slices

    def _extract_overlap(self, text: str) -> str:
        if self.chunk_overlap <= 0 or not text:
            return ""
        tail = text[-self.chunk_overlap :].strip()
        return tail

    def chunk_sections(
        self,
        sections: Sequence[ParsedSection],
        *,
        doc_id: str,
        filename: str,
        category: str = "general",
        scope: str = "shared",
        owner_id: str = "default_user",
    ) -> List[ChunkRecord]:
        records: list[ChunkRecord] = []
        chunk_index = 0

        for section in sections:
            pieces = self.split_text(section.content)
            for piece in pieces:
                records.append(
                    ChunkRecord(
                        chunk_id=f"{doc_id}::chunk_{chunk_index:04d}",
                        doc_id=doc_id,
                        chunk_index=chunk_index,
                        content=piece,
                        filename=filename,
                        section_path=section.section_path,
                        page=section.page,
                        category=category,
                        scope=scope,
                        owner_id=owner_id,
                        char_count=len(piece),
                        metadata=dict(section.metadata),
                    )
                )
                chunk_index += 1

        return records
```

---

## <a id="f-5"></a> [⬇](#f-6) 文件 5/9：`agent-service/src/agent/rag/embeddings.py`

**获取方式** A｜**作用** 向量化（fastembed 本地 bge-small-zh）

```python
"""可插拔 Embedding 提供器：支持本地 fastembed、OpenAI 兼容 API 与无向量降级。"""
from __future__ import annotations

import logging
import math
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import List, Optional, Sequence

from .config import RAGConfig

logger = logging.getLogger("procure_agent.rag")

_BGE_ZH_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


def _l2_normalize(vec: Sequence[float]) -> List[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 1e-12:
        return [0.0 for _ in vec]
    return [float(x) / norm for x in vec]


class EmbeddingProvider(ABC):
    """向量生成统一接口。"""

    mode: str = "none"
    model_name: str = ""

    @property
    def is_available(self) -> bool:
        return False

    @abstractmethod
    def embed_documents(self, texts: Sequence[str]) -> List[List[float]]:
        """批量编码文档切片，返回 L2 归一化后的向量列表。"""

    @abstractmethod
    def embed_query(self, text: str) -> List[float]:
        """编码单条检索查询，返回 L2 归一化向量。"""


class NullEmbeddingProvider(EmbeddingProvider):
    """纯 BM25 降级模式占位提供器。"""

    mode = "none"
    model_name = "bm25-only"

    @property
    def is_available(self) -> bool:
        return False

    def embed_documents(self, texts: Sequence[str]) -> List[List[float]]:
        return [[] for _ in texts]

    def embed_query(self, text: str) -> List[float]:
        return []


class FastEmbedProvider(EmbeddingProvider):
    """本地轻量 ONNX 向量模型（默认 BAAI/bge-small-zh-v1.5，90MB，免费离线）。

    采用懒加载：只在首次向量化或检索时加载模型，避免拖慢 FastAPI 启动。
    如果本地模型因离线且无缓存而加载失败，会自动标记为不可用并回退到 BM25。
    """

    mode = "local"

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-zh-v1.5",
        cache_dir: Optional[str] = None,
        batch_size: int = 32,
    ):
        self.model_name = model_name
        self.cache_dir = cache_dir
        self.batch_size = max(1, batch_size)
        self._model = None
        self._load_failed = False
        self._lock = threading.Lock()

    def _ensure_model(self):
        if self._model is not None:
            return self._model
        if self._load_failed:
            return None
        with self._lock:
            if self._model is not None:
                return self._model
            if self._load_failed:
                return None
            try:
                from fastembed import TextEmbedding

                kwargs = {"model_name": self.model_name}
                if self.cache_dir:
                    Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
                    kwargs["cache_dir"] = self.cache_dir
                logger.info("Loading local FastEmbed model: %s", self.model_name)
                self._model = TextEmbedding(**kwargs)
                return self._model
            except Exception as exc:
                self._load_failed = True
                logger.warning(
                    "FastEmbed model '%s' unavailable (%s); falling back to BM25-only retrieval",
                    self.model_name,
                    exc,
                )
                return None

    @property
    def is_available(self) -> bool:
        return not self._load_failed

    def _format_query(self, text: str) -> str:
        lower = self.model_name.lower()
        if "bge" in lower and "zh" in lower and not text.startswith(_BGE_ZH_QUERY_PREFIX):
            return f"{_BGE_ZH_QUERY_PREFIX}{text}"
        return text

    def embed_documents(self, texts: Sequence[str]) -> List[List[float]]:
        if not texts:
            return []
        model = self._ensure_model()
        if model is None:
            return [[] for _ in texts]
        vectors = list(model.embed(list(texts), batch_size=self.batch_size))
        return [_l2_normalize(v.tolist() if hasattr(v, "tolist") else v) for v in vectors]

    def embed_query(self, text: str) -> List[float]:
        if not text:
            return []
        model = self._ensure_model()
        if model is None:
            return []
        formatted = self._format_query(text)
        vectors = list(model.embed([formatted], batch_size=1))
        if not vectors:
            return []
        v = vectors[0]
        return _l2_normalize(v.tolist() if hasattr(v, "tolist") else v)


class OpenAICompatEmbeddingProvider(EmbeddingProvider):
    """OpenAI 兼容 Embedding API 提供器（适配硅基流动 / DashScope / OpenAI / Ollama / vLLM）。"""

    mode = "openai_compat"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model_name: str,
        timeout: float = 30.0,
        batch_size: int = 32,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self.timeout = timeout
        self.batch_size = max(1, batch_size)
        self._failed = False

    @property
    def is_available(self) -> bool:
        return bool(self.base_url and self.model_name) and not self._failed

    def _request_batch(self, batch: Sequence[str]) -> List[List[float]]:
        import httpx

        url = f"{self.base_url}/embeddings"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload = {"model": self.model_name, "input": list(batch)}
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            body = resp.json()

        data = sorted(body.get("data", []), key=lambda item: item.get("index", 0))
        return [_l2_normalize(item["embedding"]) for item in data]

    def embed_documents(self, texts: Sequence[str]) -> List[List[float]]:
        if not texts or not self.is_available:
            return [[] for _ in texts]
        results: list[list[float]] = []
        try:
            for start in range(0, len(texts), self.batch_size):
                batch = texts[start : start + self.batch_size]
                results.extend(self._request_batch(batch))
            return results
        except Exception as exc:
            logger.warning("OpenAI-compatible embedding request failed (%s); falling back to BM25", exc)
            return [[] for _ in texts]

    def embed_query(self, text: str) -> List[float]:
        if not text or not self.is_available:
            return []
        vecs = self.embed_documents([text])
        return vecs[0] if vecs else []


def build_embedding_provider(config: RAGConfig) -> EmbeddingProvider:
    """按配置构造 Embedding Provider，失败或配置不完整时降级为 BM25。"""
    provider = (config.embedding_provider or "local").strip().lower()
    if provider in {"none", "bm25", "off", "disabled"}:
        return NullEmbeddingProvider()

    if provider in {"openai", "openai_compat", "api"}:
        if not config.embedding_api_base:
            logger.warning(
                "RAG_EMBEDDING_PROVIDER=%s but RAG_EMBEDDING_API_BASE is empty; falling back to BM25",
                provider,
            )
            return NullEmbeddingProvider()
        return OpenAICompatEmbeddingProvider(
            base_url=config.embedding_api_base,
            api_key=config.embedding_api_key,
            model_name=config.embedding_model,
            timeout=config.embedding_timeout,
            batch_size=config.embedding_batch_size,
        )

    # 默认 local (fastembed)
    return FastEmbedProvider(
        model_name=config.embedding_model,
        cache_dir=config.embedding_cache_dir or None,
        batch_size=config.embedding_batch_size,
    )
```

---

## <a id="f-6"></a> [⬇](#f-7) 文件 6/9：`agent-service/src/agent/rag/store.py`

**获取方式** A｜**作用** 向量+分块存 MongoDB

```python
"""RAG 存储抽象：支持 MongoDB 持久化存储与内存回退存储（单测零外部依赖）。"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import List, Optional, Sequence

from .models import ChunkRecord, DocumentRecord

logger = logging.getLogger("procure_agent.rag")


def _scope_matches(
    item_scope: str,
    user_id: Optional[str],
    include_shared: bool = True,
) -> bool:
    if user_id is None:
        return True
    if include_shared and item_scope == "shared":
        return True
    return item_scope == f"user:{user_id}"


class BaseRAGStore(ABC):
    """知识库文档与切片存储接口。"""

    backend_name: str = "base"

    @abstractmethod
    def get_document(self, doc_id: str) -> Optional[DocumentRecord]:
        ...

    @abstractmethod
    def find_document_by_hash(self, file_hash: str, scope: str) -> Optional[DocumentRecord]:
        ...

    @abstractmethod
    def list_documents(
        self,
        *,
        category: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> List[DocumentRecord]:
        ...

    @abstractmethod
    def save_document_and_chunks(
        self,
        document: DocumentRecord,
        chunks: Sequence[ChunkRecord],
    ) -> None:
        ...

    @abstractmethod
    def delete_document(self, doc_id: str) -> bool:
        ...

    @abstractmethod
    def get_chunks_by_doc(self, doc_id: str) -> List[ChunkRecord]:
        ...

    @abstractmethod
    def get_chunk_window(
        self,
        doc_id: str,
        chunk_index: int,
        window: int = 1,
    ) -> List[ChunkRecord]:
        ...

    @abstractmethod
    def query_chunks(
        self,
        *,
        category: Optional[str] = None,
        doc_id: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> List[ChunkRecord]:
        ...


class InMemoryRAGStore(BaseRAGStore):
    """纯内存 RAG 存储，适用于离线单元测试或无 MongoDB 环境回退。"""

    backend_name = "memory"

    def __init__(self) -> None:
        self._docs: dict[str, DocumentRecord] = {}
        self._chunks: dict[str, list[ChunkRecord]] = {}

    def get_document(self, doc_id: str) -> Optional[DocumentRecord]:
        return self._docs.get(doc_id)

    def find_document_by_hash(self, file_hash: str, scope: str) -> Optional[DocumentRecord]:
        for doc in self._docs.values():
            if doc.file_hash == file_hash and doc.scope == scope:
                return doc
        return None

    def list_documents(
        self,
        *,
        category: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> List[DocumentRecord]:
        docs = []
        for doc in self._docs.values():
            if category and doc.category != category:
                continue
            if not _scope_matches(doc.scope, user_id, include_shared):
                continue
            docs.append(doc)
        docs.sort(key=lambda d: d.updated_at or d.created_at, reverse=True)
        return docs

    def save_document_and_chunks(
        self,
        document: DocumentRecord,
        chunks: Sequence[ChunkRecord],
    ) -> None:
        self._docs[document.doc_id] = document
        self._chunks[document.doc_id] = sorted(list(chunks), key=lambda c: c.chunk_index)

    def delete_document(self, doc_id: str) -> bool:
        existed = doc_id in self._docs
        self._docs.pop(doc_id, None)
        self._chunks.pop(doc_id, None)
        return existed

    def get_chunks_by_doc(self, doc_id: str) -> List[ChunkRecord]:
        return list(self._chunks.get(doc_id, []))

    def get_chunk_window(
        self,
        doc_id: str,
        chunk_index: int,
        window: int = 1,
    ) -> List[ChunkRecord]:
        chunks = self._chunks.get(doc_id, [])
        lo = max(0, chunk_index - max(0, window))
        hi = chunk_index + max(0, window)
        return [c for c in chunks if lo <= c.chunk_index <= hi]

    def query_chunks(
        self,
        *,
        category: Optional[str] = None,
        doc_id: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> List[ChunkRecord]:
        out: list[ChunkRecord] = []
        target_docs = [doc_id] if doc_id else list(self._chunks.keys())
        for d_id in target_docs:
            for chunk in self._chunks.get(d_id, []):
                if category and chunk.category != category:
                    continue
                if not _scope_matches(chunk.scope, user_id, include_shared):
                    continue
                out.append(chunk)
        return out


class MongoRAGStore(BaseRAGStore):
    """MongoDB 持久化 RAG 存储（复用项目现有 procure_agent 数据库）。"""

    backend_name = "mongodb"

    def __init__(
        self,
        uri: str = "mongodb://localhost:27017",
        db_name: str = "procure_agent",
        docs_collection: str = "rag_documents",
        chunks_collection: str = "rag_chunks",
        timeout_ms: int = 3000,
    ) -> None:
        from pymongo import MongoClient

        self._client = MongoClient(uri, serverSelectionTimeoutMS=timeout_ms)
        # 快速探测连通性，连不上立即抛错让调用方优雅降级
        self._client.admin.command("ping")
        self._db = self._client[db_name]
        self._docs = self._db[docs_collection]
        self._chunks = self._db[chunks_collection]

        self._docs.create_index("doc_id", unique=True)
        self._docs.create_index([("file_hash", 1), ("scope", 1)])
        self._docs.create_index("category")
        self._chunks.create_index("chunk_id", unique=True)
        self._chunks.create_index([("doc_id", 1), ("chunk_index", 1)])
        self._chunks.create_index([("scope", 1), ("category", 1)])
        logger.info("MongoRAGStore initialized: %s.(%s, %s)", db_name, docs_collection, chunks_collection)

    @staticmethod
    def _build_scope_filter(user_id: Optional[str], include_shared: bool) -> dict:
        if user_id is None:
            return {}
        allowed = [f"user:{user_id}"]
        if include_shared:
            allowed.append("shared")
        return {"scope": {"$in": allowed}}

    def get_document(self, doc_id: str) -> Optional[DocumentRecord]:
        raw = self._docs.find_one({"doc_id": doc_id})
        return DocumentRecord.from_dict(raw) if raw else None

    def find_document_by_hash(self, file_hash: str, scope: str) -> Optional[DocumentRecord]:
        raw = self._docs.find_one({"file_hash": file_hash, "scope": scope})
        return DocumentRecord.from_dict(raw) if raw else None

    def list_documents(
        self,
        *,
        category: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> List[DocumentRecord]:
        query: dict = self._build_scope_filter(user_id, include_shared)
        if category:
            query["category"] = category
        cursor = self._docs.find(query).sort("updated_at", -1)
        return [DocumentRecord.from_dict(doc) for doc in cursor]

    def save_document_and_chunks(
        self,
        document: DocumentRecord,
        chunks: Sequence[ChunkRecord],
    ) -> None:
        self._docs.replace_one(
            {"doc_id": document.doc_id},
            document.to_dict(),
            upsert=True,
        )
        self._chunks.delete_many({"doc_id": document.doc_id})
        if chunks:
            self._chunks.insert_many([c.to_dict(include_embedding=True) for c in chunks])

    def delete_document(self, doc_id: str) -> bool:
        res = self._docs.delete_one({"doc_id": doc_id})
        self._chunks.delete_many({"doc_id": doc_id})
        return res.deleted_count > 0

    def get_chunks_by_doc(self, doc_id: str) -> List[ChunkRecord]:
        cursor = self._chunks.find({"doc_id": doc_id}).sort("chunk_index", 1)
        return [ChunkRecord.from_dict(c) for c in cursor]

    def get_chunk_window(
        self,
        doc_id: str,
        chunk_index: int,
        window: int = 1,
    ) -> List[ChunkRecord]:
        lo = max(0, chunk_index - max(0, window))
        hi = chunk_index + max(0, window)
        cursor = self._chunks.find(
            {"doc_id": doc_id, "chunk_index": {"$gte": lo, "$lte": hi}}
        ).sort("chunk_index", 1)
        return [ChunkRecord.from_dict(c) for c in cursor]

    def query_chunks(
        self,
        *,
        category: Optional[str] = None,
        doc_id: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> List[ChunkRecord]:
        query: dict = self._build_scope_filter(user_id, include_shared)
        if category:
            query["category"] = category
        if doc_id:
            query["doc_id"] = doc_id
        cursor = self._chunks.find(query)
        return [ChunkRecord.from_dict(c) for c in cursor]
```

---

## <a id="f-7"></a> [⬇](#f-8) 文件 7/9：`agent-service/src/agent/rag/retriever.py`

**获取方式** A｜**作用** BM25+向量双路检索 RRF 融合

```python
"""双路混合检索器：向量语义检索 + BM25 关键词检索 + RRF 倒数排名融合。"""
from __future__ import annotations

import time
from typing import Any, List, Optional, Tuple

from ..memory.scoring import bm25, tokenize
from .config import RAGConfig
from .embeddings import EmbeddingProvider
from .models import ChunkRecord, SearchHit
from .store import BaseRAGStore


def _cosine_scores(query_vec: list[float], chunks: list[ChunkRecord]) -> list[Optional[float]]:
    """计算 query 与候选切片的余弦相似度（向量已 L2 归一化，点积即余弦相似度）。"""
    if not query_vec:
        return [None] * len(chunks)

    dim = len(query_vec)
    valid_indices: list[int] = []
    valid_vecs: list[list[float]] = []
    for idx, chunk in enumerate(chunks):
        emb = chunk.embedding
        if emb and len(emb) == dim:
            valid_indices.append(idx)
            valid_vecs.append(emb)

    if not valid_indices:
        return [None] * len(chunks)

    scores: list[Optional[float]] = [None] * len(chunks)
    try:
        import numpy as np

        mat = np.asarray(valid_vecs, dtype=np.float32)
        q = np.asarray(query_vec, dtype=np.float32)
        dots = mat @ q
        for pos, val in zip(valid_indices, dots.tolist()):
            scores[pos] = float(val)
    except Exception:
        for pos, vec in zip(valid_indices, valid_vecs):
            scores[pos] = sum(a * b for a, b in zip(query_vec, vec))
    return scores


class HybridRetriever:
    """结合语义向量与中英混合 BM25 的 RRF 混合检索器。"""

    def __init__(
        self,
        store: BaseRAGStore,
        embedder: EmbeddingProvider,
        config: RAGConfig,
    ):
        self.store = store
        self.embedder = embedder
        self.config = config

    def search(
        self,
        query: str,
        *,
        top_k: Optional[int] = None,
        category: Optional[str] = None,
        doc_id: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> Tuple[List[SearchHit], dict[str, Any]]:
        t0 = time.perf_counter()
        cleaned_query = (query or "").strip()
        k = max(1, min(int(top_k or self.config.default_top_k), self.config.max_top_k))

        if not cleaned_query:
            return [], {
                "mode": "empty",
                "total_candidates": 0,
                "hit_count": 0,
                "latency_ms": 0.0,
            }

        candidates = self.store.query_chunks(
            category=category or None,
            doc_id=doc_id or None,
            user_id=user_id,
            include_shared=include_shared,
        )
        if not candidates:
            return [], {
                "mode": "empty",
                "total_candidates": 0,
                "hit_count": 0,
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            }

        # 1. BM25 路（精确型号/SKU/条款编号保障）
        query_tokens = tokenize(cleaned_query)
        doc_tokens = [tokenize(c.searchable_text()) for c in candidates]
        bm25_raw = bm25(query_tokens, doc_tokens) if query_tokens else [0.0] * len(candidates)

        # 2. Vector 路（语义相似度）
        query_vec: list[float] = []
        if self.embedder.is_available and self.config.vector_weight > 0:
            query_vec = self.embedder.embed_query(cleaned_query)

        vec_raw = _cosine_scores(query_vec, candidates)
        has_vector = any(v is not None for v in vec_raw)

        # 3. RRF 排名融合
        rrf_k = self.config.rrf_k
        vec_ranks: dict[int, int] = {}
        if has_vector:
            vec_order = [
                idx
                for idx, val in sorted(
                    enumerate(vec_raw),
                    key=lambda pair: pair[1] if pair[1] is not None else -1.0,
                    reverse=True,
                )
                if val is not None and val >= self.config.min_vector_similarity
            ]
            for rank_pos, idx in enumerate(vec_order, start=1):
                vec_ranks[idx] = rank_pos

        bm25_ranks: dict[int, int] = {}
        bm25_order = [
            idx
            for idx, val in sorted(
                enumerate(bm25_raw),
                key=lambda pair: pair[1],
                reverse=True,
            )
            if val >= self.config.min_bm25_score
        ]
        for rank_pos, idx in enumerate(bm25_order, start=1):
            bm25_ranks[idx] = rank_pos

        fused_entries: list[tuple[int, float, Optional[float], float]] = []
        v_w = self.config.vector_weight if has_vector else 0.0
        b_w = self.config.bm25_weight if has_vector else 1.0

        active_indices = set(vec_ranks.keys()) | set(bm25_ranks.keys())
        for idx in active_indices:
            score = 0.0
            if idx in vec_ranks and v_w > 0:
                score += v_w / (rrf_k + vec_ranks[idx])
            if idx in bm25_ranks and b_w > 0:
                score += b_w / (rrf_k + bm25_ranks[idx])
            if score > 0:
                fused_entries.append((idx, score, vec_raw[idx], bm25_raw[idx]))

        fused_entries.sort(
            key=lambda item: (
                item[1],
                item[2] if item[2] is not None else -1.0,
                item[3],
            ),
            reverse=True,
        )

        hits: list[SearchHit] = []
        for rank_num, (idx, score, v_score, b_score) in enumerate(fused_entries[:k], start=1):
            hit = SearchHit(
                chunk=candidates[idx],
                score=score,
                rank=rank_num,
                vector_score=v_score,
                bm25_score=b_score,
            )
            hit.citation = hit.format_citation()
            hits.append(hit)

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        mode = "hybrid" if has_vector else "bm25"
        meta = {
            "mode": mode,
            "embedding_model": self.embedder.model_name if has_vector else "bm25-only",
            "total_candidates": len(candidates),
            "hit_count": len(hits),
            "top_score": round(hits[0].score, 6) if hits else 0.0,
            "latency_ms": latency_ms,
        }
        return hits, meta
```

---

## <a id="f-8"></a> [⬇](#f-9) 文件 8/9：`agent-service/src/agent/rag/service.py`

**获取方式** A｜**作用** 对外服务门面

```python
"""RAG 服务统一门面（文档入库、去重、混合检索、上下文扩展、删除、重建索引）。"""
from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional, Tuple

from .chunker import StructureAwareChunker
from .config import DEFAULT_RAG_CONFIG, RAGConfig
from .embeddings import EmbeddingProvider, build_embedding_provider
from .loaders import is_supported_filename, load_document_bytes
from .models import ChunkRecord, DocumentRecord, IngestResult, SearchHit
from .retriever import HybridRetriever
from .store import BaseRAGStore, InMemoryRAGStore, MongoRAGStore

logger = logging.getLogger("procure_agent.rag")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _normalize_scope(scope: str, user_id: str) -> str:
    clean = (scope or "shared").strip().lower()
    if clean in {"shared", "public", "global"}:
        return "shared"
    if clean.startswith("user:"):
        return clean
    return f"user:{user_id or 'default_user'}"


class RAGService:
    """企业知识库 RAG 核心服务。"""

    def __init__(
        self,
        config: Optional[RAGConfig] = None,
        store: Optional[BaseRAGStore] = None,
        embedder: Optional[EmbeddingProvider] = None,
    ):
        self.config = config or DEFAULT_RAG_CONFIG
        self.store = store or self._build_default_store(self.config)
        self.embedder = embedder or build_embedding_provider(self.config)
        self.chunker = StructureAwareChunker(
            chunk_size=self.config.chunk_size,
            chunk_overlap=self.config.chunk_overlap,
            min_chunk_size=self.config.min_chunk_size,
        )
        self.retriever = HybridRetriever(self.store, self.embedder, self.config)
        self._upload_dir = Path(self.config.upload_dir)

    @staticmethod
    def _build_default_store(config: RAGConfig) -> BaseRAGStore:
        try:
            return MongoRAGStore(
                uri=config.mongodb_uri,
                db_name=config.mongodb_db_name,
                docs_collection=config.docs_collection,
                chunks_collection=config.chunks_collection,
            )
        except Exception as exc:
            logger.warning(
                "MongoRAGStore unavailable (%s); falling back to InMemoryRAGStore",
                exc,
            )
            return InMemoryRAGStore()

    def _persist_source_file(self, doc_id: str, filename: str, data: bytes) -> str:
        try:
            self._upload_dir.mkdir(parents=True, exist_ok=True)
            safe_name = Path(filename).name.replace(" ", "_")
            target = self._upload_dir / f"{doc_id}_{safe_name}"
            target.write_bytes(data)
            return str(target)
        except Exception as exc:
            logger.warning("Failed to persist source file for %s: %s", filename, exc)
            return ""

    def ingest_bytes(
        self,
        data: bytes,
        filename: str,
        *,
        category: str = "general",
        user_id: str = "default_user",
        scope: str = "shared",
        description: str = "",
        overwrite: bool = False,
        persist_file: bool = True,
    ) -> IngestResult:
        if not filename or not is_supported_filename(filename):
            raise ValueError(f"不支持的文件格式: {filename}")

        max_bytes = self.config.max_file_size_mb * 1024 * 1024
        if len(data) > max_bytes:
            raise ValueError(f"文件大小超过限制 ({self.config.max_file_size_mb} MB)")
        if not data:
            raise ValueError("上传的文件为空")

        norm_scope = _normalize_scope(scope, user_id)
        norm_category = (category or "general").strip().lower() or "general"
        file_hash = hashlib.sha256(data).hexdigest()

        existing = self.store.find_document_by_hash(file_hash, norm_scope)
        if existing and not overwrite:
            return IngestResult(
                document=existing,
                status="duplicate",
                chunks_indexed=existing.chunk_count,
                embedding_mode=existing.embedding_mode,
            )

        doc_id = existing.doc_id if existing else f"doc_{uuid.uuid4().hex[:12]}"
        sections = load_document_bytes(data, filename)
        if not sections:
            raise ValueError(f"无法从文件 '{filename}' 提取有效文本内容")

        chunks = self.chunker.chunk_sections(
            sections,
            doc_id=doc_id,
            filename=Path(filename).name,
            category=norm_category,
            scope=norm_scope,
            owner_id=user_id,
        )
        if not chunks:
            raise ValueError(f"文件 '{filename}' 切分结果为空")

        embedding_mode = "bm25"
        if self.embedder.is_available:
            texts = [c.searchable_text() for c in chunks]
            vectors = self.embedder.embed_documents(texts)
            if vectors and len(vectors) == len(chunks) and any(vectors):
                for chunk, vec in zip(chunks, vectors):
                    chunk.embedding = vec if vec else None
                embedding_mode = self.embedder.mode

        stored_path = (
            self._persist_source_file(doc_id, filename, data)
            if persist_file
            else ""
        )
        now = _now_iso()
        doc = DocumentRecord(
            doc_id=doc_id,
            filename=Path(filename).name,
            file_ext=Path(filename).suffix.lower(),
            file_hash=file_hash,
            file_size=len(data),
            category=norm_category,
            scope=norm_scope,
            owner_id=user_id,
            chunk_count=len(chunks),
            status="indexed",
            embedding_model=self.embedder.model_name if embedding_mode != "bm25" else "bm25-only",
            embedding_mode=embedding_mode,
            description=(description or "").strip(),
            stored_path=stored_path,
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self.store.save_document_and_chunks(doc, chunks)
        status = "replaced" if existing else "created"
        logger.info(
            "RAG ingested %s (%s): doc_id=%s chunks=%d mode=%s",
            doc.filename,
            status,
            doc.doc_id,
            len(chunks),
            embedding_mode,
        )
        return IngestResult(
            document=doc,
            status=status,
            chunks_indexed=len(chunks),
            embedding_mode=embedding_mode,
        )

    def ingest_file(
        self,
        path: str | Path,
        *,
        category: str = "general",
        user_id: str = "default_user",
        scope: str = "shared",
        description: str = "",
        overwrite: bool = False,
        persist_file: bool = False,
    ) -> IngestResult:
        file_path = Path(path)
        return self.ingest_bytes(
            file_path.read_bytes(),
            file_path.name,
            category=category,
            user_id=user_id,
            scope=scope,
            description=description,
            overwrite=overwrite,
            persist_file=persist_file,
        )

    def search(
        self,
        query: str,
        *,
        top_k: Optional[int] = None,
        category: Optional[str] = None,
        doc_id: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> Tuple[List[SearchHit], dict[str, Any]]:
        return self.retriever.search(
            query,
            top_k=top_k,
            category=category,
            doc_id=doc_id,
            user_id=user_id,
            include_shared=include_shared,
        )

    def list_docs(
        self,
        *,
        category: Optional[str] = None,
        user_id: Optional[str] = None,
        include_shared: bool = True,
    ) -> List[DocumentRecord]:
        return self.store.list_documents(
            category=category or None,
            user_id=user_id,
            include_shared=include_shared,
        )

    def get_doc(self, doc_id: str) -> Optional[DocumentRecord]:
        return self.store.get_document(doc_id)

    def get_doc_chunks(self, doc_id: str) -> List[ChunkRecord]:
        return self.store.get_chunks_by_doc(doc_id)

    def get_chunk_context(
        self,
        doc_id: str,
        chunk_index: int,
        window: int = 1,
    ) -> List[ChunkRecord]:
        return self.store.get_chunk_window(doc_id, chunk_index, window=window)

    def delete_doc(self, doc_id: str) -> bool:
        doc = self.store.get_document(doc_id)
        if doc and doc.stored_path:
            try:
                p = Path(doc.stored_path)
                if p.exists() and p.is_file():
                    p.unlink()
            except Exception as exc:
                logger.warning("Failed to remove stored file %s: %s", doc.stored_path, exc)
        return self.store.delete_document(doc_id)

    def stats(self, *, user_id: Optional[str] = None) -> dict[str, Any]:
        docs = self.list_docs(user_id=user_id, include_shared=True)
        categories: dict[str, int] = {}
        total_chunks = 0
        for d in docs:
            categories[d.category] = categories.get(d.category, 0) + 1
            total_chunks += d.chunk_count
        return {
            "enabled": self.config.enabled,
            "store_backend": self.store.backend_name,
            "embedding_provider": self.embedder.mode,
            "embedding_model": self.embedder.model_name,
            "document_count": len(docs),
            "chunk_count": total_chunks,
            "categories": categories,
        }


_singleton_lock = threading.Lock()
_singleton_service: Optional[RAGService] = None


def get_rag_service() -> RAGService:
    """获取进程级共享 RAGService 单例。"""
    global _singleton_service
    if _singleton_service is not None:
        return _singleton_service
    with _singleton_lock:
        if _singleton_service is None:
            _singleton_service = RAGService()
        return _singleton_service


def set_rag_service(service: Optional[RAGService]) -> None:
    """测试注入或重置 RAGService 单例。"""
    global _singleton_service
    with _singleton_lock:
        _singleton_service = service
```

---

## <a id="f-9"></a> [⬇](#verify) 文件 9/9：`agent-service/src/agent/rag/__init__.py`

**获取方式** A｜**说明** 包初始化（最后创建）

```python
"""Procure Agent Harness 企业知识库 RAG 模块。"""
from .config import DEFAULT_RAG_CONFIG, RAGConfig
from .models import (
    SUPPORTED_CATEGORIES,
    ChunkRecord,
    DocumentRecord,
    IngestResult,
    ParsedSection,
    SearchHit,
)
from .service import RAGService, get_rag_service, set_rag_service

__all__ = [
    "DEFAULT_RAG_CONFIG",
    "RAGConfig",
    "SUPPORTED_CATEGORIES",
    "ChunkRecord",
    "DocumentRecord",
    "IngestResult",
    "ParsedSection",
    "SearchHit",
    "RAGService",
    "get_rag_service",
    "set_rag_service",
]
```

---

<a id="verify"></a>
## 本章验证

```powershell
uv run python -c "import src.agent.rag; print('rag 包导入 OK')"  # 首次会下载 90MB 向量模型
```

---

[上一章：07-三层记忆系统](07-三层记忆系统.md) ｜ [下一章：09-Agent工具集（一）](09-Agent工具集（一）.md)
