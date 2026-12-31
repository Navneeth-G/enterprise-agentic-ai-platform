// Turns one of our Markdown documents into a presentable Word file.
// Usage: node md2docx.js <input.md> <output.docx> <image-dir> <subtitle> <footer-text>
// Pictures: an .svg in the Markdown is read as a .png with the same name from <image-dir>.

const fs = require("fs");
const path = require("path");
const { marked } = require("marked");
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, Table, TableRow, TableCell,
  WidthType, ShadingType, BorderStyle, ImageRun, ExternalHyperlink, AlignmentType,
  LevelFormat, Footer, PageNumber, PageOrientation, LineRuleType,
} = require("docx");

const [, , inFile, outFile, imgDir, subtitle = "", footerText = ""] = process.argv;
if (!inFile || !outFile || !imgDir) {
  console.error("Usage: node md2docx.js <input.md> <output.docx> <image-dir> [subtitle] [footer]");
  process.exit(2);
}

const FONT = "Arial";
const MONO = "Consolas";
const NAVY = "1F3A5F";
const BLUE = "2E6DA4";
const GREY = "6B7785";
const LINE = "B8C4D0";
const HEAD_FILL = "DCE6F0";
const CODE_FILL = "F3F5F7";

const PAGE_W = 11906; // A4 portrait, in DXA (1440 = 1 inch)
const PAGE_H = 16838;
const MARGIN = 1134; // 2 cm
const CONTENT_W = PAGE_W - 2 * MARGIN;
const LANDSCAPE_CONTENT_W = PAGE_H - 2 * MARGIN;

const decode = (s) =>
  s.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");

// ---------- inline text ----------
function inline(tokens, style = {}) {
  const runs = [];
  for (const t of tokens || []) {
    switch (t.type) {
      case "text":
      case "escape":
        if (t.tokens && t.tokens.length) runs.push(...inline(t.tokens, style));
        else runs.push(new TextRun({ text: decode(t.text), ...style }));
        break;
      case "strong":
        runs.push(...inline(t.tokens, { ...style, bold: true }));
        break;
      case "em":
        runs.push(...inline(t.tokens, { ...style, italics: true }));
        break;
      case "del":
        runs.push(...inline(t.tokens, { ...style, strike: true }));
        break;
      case "codespan":
        runs.push(new TextRun({
          text: decode(t.text), ...style, font: MONO,
          shading: { type: ShadingType.CLEAR, fill: "EEF1F4", color: "auto" },
        }));
        break;
      case "link":
        if (t.href.startsWith("#")) {
          runs.push(...inline(t.tokens, style)); // links inside the document become plain text
        } else {
          runs.push(new ExternalHyperlink({
            link: t.href,
            children: inline(t.tokens, { ...style, color: BLUE, underline: {} }),
          }));
        }
        break;
      case "br":
        runs.push(new TextRun({ text: "", break: 1 }));
        break;
      case "image":
        break; // pictures are handled as their own paragraph
      default:
        if (t.text) runs.push(new TextRun({ text: decode(t.text), ...style }));
    }
  }
  return runs;
}

// ---------- pictures ----------
function pngSize(buf) {
  return { w: buf.readUInt32BE(16), h: buf.readUInt32BE(20) };
}

function imageParagraph(img, widthDxa) {
  let file = path.join(path.dirname(inFile), img.href);
  if (file.toLowerCase().endsWith(".svg")) {
    file = path.join(imgDir, path.basename(file).replace(/\.svg$/i, ".png"));
  }
  const data = fs.readFileSync(file);
  const { w, h } = pngSize(data);
  const widthPx = Math.round((widthDxa / 1440) * 96);
  return new Paragraph({
    alignment: AlignmentType.CENTER,
    spacing: { before: 120, after: 120, line: 240, lineRule: LineRuleType.AUTO },
    children: [new ImageRun({
      type: "png", data,
      transformation: { width: widthPx, height: Math.round((widthPx * h) / w) },
      altText: { name: img.text, title: img.text, description: img.text },
    })],
  });
}

// ---------- blocks ----------
function codeBlock(text, indent = 0) {
  const lines = text.replace(/\s+$/, "").split("\n");
  // Short boxes stay on one page. Long ones may break, or they would leave big gaps.
  const keep = lines.length <= 25;
  return lines.map((line, i) => new Paragraph({
    keepNext: keep && i < lines.length - 1,
    keepLines: true,
    shading: { type: ShadingType.CLEAR, fill: CODE_FILL, color: "auto" },
    indent: { left: indent + 160, right: 160 },
    spacing: { before: i === 0 ? 80 : 0, after: i === lines.length - 1 ? 160 : 0, line: 260 },
    children: [new TextRun({ text: line || " ", font: MONO, size: 18 })],
  }));
}

let listInstance = 0;
function list(token, level = 0, out = []) {
  const reference = token.ordered ? "numbers" : "bullets";
  const instance = ++listInstance;
  for (const item of token.items) {
    let first = true;
    for (const child of item.tokens) {
      if (child.type === "text" || child.type === "paragraph") {
        out.push(new Paragraph({
          numbering: first ? { reference, level, instance } : undefined,
          indent: first ? undefined : { left: 400 * (level + 1) + 100 },
          spacing: { after: 60 },
          children: inline(child.tokens || [{ type: "text", text: child.text }]),
        }));
        first = false;
      } else if (child.type === "list") {
        list(child, level + 1, out);
      } else if (child.type === "code") {
        out.push(...codeBlock(child.text, 400 * (level + 1) + 100));
      }
    }
  }
  return out;
}

function table(token) {
  const cols = token.header.length;
  // Every column first gets room for its longest word, so no word breaks letter by letter.
  // The rest of the width goes to the columns with the most text.
  const CHAR = 110; // about one character at 9.5 pt bold, in DXA
  const PAD = 240; // the cell's left and right margins
  const stats = Array.from({ length: cols }, (_, c) => {
    const texts = [token.header[c].text, ...token.rows.map((r) => (r[c] ? r[c].text : ""))];
    const avg = texts.reduce((a, s) => a + s.length, 0) / texts.length;
    const longestWord = Math.max(...texts.flatMap((s) => s.split(/\s+/)).map((w) => w.length));
    return { min: Math.min(longestWord, 22) * CHAR + PAD, weight: Math.max(avg, 3) };
  });
  let widths = stats.map((s) => s.min);
  const spare = CONTENT_W - widths.reduce((a, b) => a + b, 0);
  if (spare > 0) {
    const totalWeight = stats.reduce((a, s) => a + s.weight, 0);
    widths = widths.map((w, c) => w + (stats[c].weight / totalWeight) * spare);
  } else {
    const scale = CONTENT_W / widths.reduce((a, b) => a + b, 0);
    widths = widths.map((w) => w * scale);
  }
  widths = widths.map(Math.floor);
  widths[cols - 1] += CONTENT_W - widths.reduce((a, b) => a + b, 0);

  const border = { style: BorderStyle.SINGLE, size: 4, color: LINE };
  const cell = (c, i, header) => new TableCell({
    width: { size: widths[i], type: WidthType.DXA },
    shading: header ? { type: ShadingType.CLEAR, fill: HEAD_FILL, color: "auto" } : undefined,
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    children: [new Paragraph({
      spacing: { after: 0, line: 260 },
      children: inline(c ? c.tokens : [], header ? { bold: true, size: 19, color: NAVY } : { size: 19 }),
    })],
  });

  return new Table({
    width: { size: CONTENT_W, type: WidthType.DXA },
    columnWidths: widths,
    borders: { top: border, bottom: border, left: border, right: border, insideHorizontal: border, insideVertical: border },
    rows: [
      new TableRow({ tableHeader: true, cantSplit: true, children: token.header.map((c, i) => cell(c, i, true)) }),
      ...token.rows.map((r) => new TableRow({ cantSplit: true, children: r.map((c, i) => cell(c, i, false)) })),
    ],
  });
}

// ---------- the document ----------
const tokens = marked.lexer(fs.readFileSync(inFile, "utf8"));
let title = "Document";
const sections = [];
let current = [];
let lastWasHeading = false;
const spacer = () => new Paragraph({ spacing: { after: 120 }, children: [] });

for (const t of tokens) {
  const pushed = [];
  switch (t.type) {
    case "heading": {
      if (t.depth === 1) {
        title = decode(t.text);
        pushed.push(new Paragraph({ heading: HeadingLevel.TITLE, children: inline(t.tokens) }));
        if (subtitle) {
          pushed.push(new Paragraph({
            spacing: { after: 240 },
            border: { bottom: { style: BorderStyle.SINGLE, size: 8, color: BLUE, space: 6 } },
            children: [new TextRun({ text: subtitle, size: 28, color: BLUE })],
          }));
        }
      } else {
        const level = { 2: HeadingLevel.HEADING_1, 3: HeadingLevel.HEADING_2 }[t.depth] || HeadingLevel.HEADING_3;
        pushed.push(new Paragraph({ heading: level, children: inline(t.tokens) }));
      }
      break;
    }
    case "paragraph": {
      const img = t.tokens.length === 1 && t.tokens[0].type === "image" ? t.tokens[0] : null;
      if (img) {
        // A wide picture gets a landscape page of its own, together with its heading.
        const carried = lastWasHeading ? [current.pop()] : [];
        sections.push({ landscape: false, children: current });
        sections.push({ landscape: true, children: [...carried, imageParagraph(img, LANDSCAPE_CONTENT_W)] });
        current = [];
        lastWasHeading = false;
        continue;
      }
      // A line ending in ":" introduces what follows, so keep it on the same page.
      pushed.push(new Paragraph({
        spacing: { after: 140, line: 288 },
        keepNext: /:\s*$/.test(t.text),
        children: inline(t.tokens),
      }));
      break;
    }
    case "list":
      pushed.push(...list(t));
      pushed.push(new Paragraph({ spacing: { after: 60 }, children: [] }));
      break;
    case "table":
      pushed.push(table(t), spacer());
      break;
    case "code":
      pushed.push(...codeBlock(t.text));
      break;
    case "blockquote":
      for (const p of t.tokens) {
        if (p.tokens) {
          pushed.push(new Paragraph({
            indent: { left: 360 },
            border: { left: { style: BorderStyle.SINGLE, size: 12, color: BLUE, space: 8 } },
            children: inline(p.tokens, { italics: true }),
          }));
        }
      }
      break;
    case "hr":
      pushed.push(new Paragraph({ border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: LINE, space: 1 } }, children: [] }));
      break;
    default:
      break; // blank lines and raw HTML
  }
  if (pushed.length) {
    current.push(...pushed);
    lastWasHeading = t.type === "heading" && t.depth > 1;
  }
}
sections.push({ landscape: false, children: current });

const footer = () => new Footer({
  children: [new Paragraph({
    alignment: AlignmentType.RIGHT,
    border: { top: { style: BorderStyle.SINGLE, size: 4, color: LINE, space: 4 } },
    children: [
      new TextRun({ text: `${footerText || title}    Page `, size: 16, color: GREY }),
      new TextRun({ children: [PageNumber.CURRENT], size: 16, color: GREY }),
      new TextRun({ text: " of ", size: 16, color: GREY }),
      new TextRun({ children: [PageNumber.TOTAL_PAGES], size: 16, color: GREY }),
    ],
  })],
});

const heading = (size, color, before, after) => ({
  run: { font: FONT, size, bold: true, color },
  paragraph: { spacing: { before, after }, keepNext: true, keepLines: true },
});

const bulletLevels = [0, 1, 2].map((level) => ({
  level, format: LevelFormat.BULLET, text: level === 1 ? "\u2013" : "\u2022", alignment: AlignmentType.LEFT,
  style: { paragraph: { indent: { left: 400 * (level + 1), hanging: 260 } } },
}));
const numberLevels = [0, 1, 2].map((level) => ({
  level, format: LevelFormat.DECIMAL, text: `%${level + 1}.`, alignment: AlignmentType.LEFT,
  style: { paragraph: { indent: { left: 400 * (level + 1), hanging: 320 } } },
}));

const doc = new Document({
  title,
  creator: "Safe Query project",
  styles: {
    default: {
      document: { run: { font: FONT, size: 21, color: "1F2933" }, paragraph: { spacing: { after: 120, line: 288, lineRule: LineRuleType.AUTO } } },
      title: { run: { font: FONT, size: 52, bold: true, color: NAVY }, paragraph: { spacing: { before: 0, after: 80 }, keepNext: true } },
      heading1: heading(30, NAVY, 400, 140),
      heading2: heading(25, BLUE, 260, 100),
      heading3: heading(22, NAVY, 200, 80),
    },
  },
  numbering: {
    config: [
      { reference: "bullets", levels: bulletLevels },
      { reference: "numbers", levels: numberLevels },
    ],
  },
  sections: sections
    .filter((s) => s.children.length)
    .map((s) => ({
      properties: {
        page: {
          size: { width: PAGE_W, height: PAGE_H, orientation: s.landscape ? PageOrientation.LANDSCAPE : PageOrientation.PORTRAIT },
          margin: { top: MARGIN, right: MARGIN, bottom: MARGIN, left: MARGIN },
        },
      },
      footers: { default: footer() },
      children: s.children,
    })),
});

Packer.toBuffer(doc).then((buf) => {
  fs.writeFileSync(outFile, buf);
  console.log(`wrote ${outFile}`);
});
