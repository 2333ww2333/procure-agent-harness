/**
 * 模型输出的 Markdown 归一化。
 *
 * 大模型输出的 markdown 经常有细微格式破损，浏览器端直接渲染会整段退化成
 * 纯文本。这里在交给 react-markdown 之前做确定性修复（均来自真实会话中
 * 出现过的破损形态）：
 *
 * 1. ATX 标题缺空格：`##一句话结论` → `## 一句话结论`
 * 2. 正文/标题与表格头粘连：`写入成功 ✅|项目 |内容 |` + `|---|---|`
 *    → 拆成独立文本行 + 独立表格头（GFM 要求表格头独占一行，且表头
 *    单元格数必须与分隔行一致，否则整张表不识别）
 * 3. 表格列数对齐：单元格数按分隔行补齐/截断，行尾多余空单元格裁掉
 * 4. 代码围栏被压成一行：```lang 内容``` → 展开成三行
 * 5. 列表项缺空格：`-内容` → `- 内容`；`1.内容` → `1. 内容`
 *
 * 围栏代码块内部原样保留，不做任何改写。
 */

function splitCells(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

function trimTrailing(cells: string[]): string[] {
  const copy = [...cells];
  while (copy.length > 1 && copy[copy.length - 1] === "") copy.pop();
  return copy;
}

function isDelimiterRow(line: string): boolean {
  const cells = splitCells(line);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function reflow(cells: string[]): string {
  return `| ${cells.join(" | ")} |`;
}

function fitCells(cells: string[], n: number): string[] {
  const trimmed = trimTrailing(cells);
  if (trimmed.length >= n) return trimmed.slice(0, n);
  return [...trimmed, ...Array<string>(n - trimmed.length).fill("")];
}

const HEADING_NO_SPACE = /^(#{1,6})([^#\s].*)$/;
const COLLAPSED_FENCE = /^\s*(```|~~~)\s*([\w+-]*)(.+?)\1\s*$/;
const FENCE_OPEN = /^\s*(```|~~~)/;
// 只修 -/+ 列表项；不碰 * 开头的行（那是加粗文本 **xx**，误伤代价远大于收益）
const BULLET_NO_SPACE = /^([-+])([^\s-])/;
const ORDERED_NO_SPACE = /^(\d{1,2})\.(?=[^\s\d])/;

export function normalizeModelMarkdown(src: string): string {
  if (!src) return src;

  const lines = src.split("\n");
  const out: string[] = [];
  let inFence = false;
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (inFence) {
      out.push(line);
      if (/^\s*(```|~~~)\s*$/.test(line)) inFence = false;
      i++;
      continue;
    }

    // 4. 单行压扁的代码围栏：```lang 内容``` → 三行
    const collapsed = line.match(COLLAPSED_FENCE);
    if (collapsed && collapsed[3].trim()) {
      out.push(`${collapsed[1]}${collapsed[2]}`);
      out.push(collapsed[3].replace(/\s+$/, ""));
      out.push(collapsed[1]);
      i++;
      continue;
    }

    if (FENCE_OPEN.test(line)) {
      inFence = true;
      out.push(line);
      i++;
      continue;
    }

    // 2+3. 表格块修复：当前行含 | 且下一行是分隔行
    if (line.includes("|") && i + 1 < lines.length && isDelimiterRow(lines[i + 1])) {
      const n = splitCells(lines[i + 1]).length;
      const cells = splitCells(line);
      let header: string[] | null = null;
      let prose = "";

      if (trimTrailing(cells).length === n) {
        header = trimTrailing(cells);
      } else if (cells.length > 1 && trimTrailing(cells.slice(1)).length === n && cells[0]) {
        // 正文粘在表头前：第一格是散文，其余是表头
        prose = cells[0];
        header = trimTrailing(cells.slice(1));
      }

      if (header) {
        if (prose) {
          const heading = prose.match(HEADING_NO_SPACE);
          out.push(heading ? `${heading[1]} ${heading[2].trimEnd()}` : prose.trimEnd());
        }
        out.push(reflow(header));
        i += 2; // 消费表头 + 分隔行
        out.push(lines[i - 1].trim());
        // 规范化数据行直到块结束
        while (
          i < lines.length &&
          lines[i].trim() &&
          lines[i].includes("|") &&
          !isDelimiterRow(lines[i])
        ) {
          out.push(reflow(fitCells(splitCells(lines[i]), n)));
          i++;
        }
        continue;
      }
      // 修不了：原样输出，继续走常规规则
    }

    const heading = line.match(HEADING_NO_SPACE);
    if (heading) {
      out.push(`${heading[1]} ${heading[2].trimEnd()}`);
      i++;
      continue;
    }

    const bullet = line.match(BULLET_NO_SPACE);
    if (bullet) {
      out.push(`${bullet[1]} ${line.slice(bullet[1].length)}`);
      i++;
      continue;
    }

    const ordered = line.match(ORDERED_NO_SPACE);
    if (ordered) {
      out.push(line.replace(ORDERED_NO_SPACE, `${ordered[1]}. `));
      i++;
      continue;
    }

    out.push(line);
    i++;
  }

  return out.join("\n");
}
