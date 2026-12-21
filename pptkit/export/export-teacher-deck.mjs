// 课件导出器：不用 sharp（喇叭图标是画好的图）；图片支持 contain；认可 citation.image 角色。
// 用法：node export-teacher-deck.mjs <deck.json> <output.pptx>（依赖 pptxgenjs，装在同目录的 node_modules）
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import process from 'node:process';

import pptxgen from 'pptxgenjs';

const [deckPath, outputPath] = process.argv.slice(2);
if (!deckPath || !outputPath) {
  throw new Error('Usage: node export-teacher-deck.mjs <deck.json> <output.pptx>');
}

const deck = JSON.parse(await readFile(deckPath, 'utf8'));

const slideIdPattern =
  /^sld_[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const elementIdPattern =
  /^elm_[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const semanticRoles = new Set([
  'deck.title',
  'slide.title',
  'slide.subtitle',
  'content.heading',
  'content.body',
  'content.keyPoint',
  'content.instruction',
  'content.prompt',
  'content.example',
  'content.answer',
  'content.pinyin',
  'content.translation',
  'content.partOfSpeech',
  'chrome.sectionLabel',
  'chrome.lessonName',
  'metadata.teacher',
  'visual.image',
  // 图库图片的出处署名（配图模块会用到；漏了这一项，用图库图片就导不出来）
  'citation.image',
  'visual.nationalFlag',
  'media.audio',
  'media.video',
  'data.table',
  'data.chart',
  'diagram.shape',
  'diagram.connector',
  'navigation.pageNumber',
  'decoration',
]);

function validateSceneContract(source) {
  if (source?.schemaVersion !== 'openmaic-teacher-deck/1.0') {
    throw new Error('课件场景格式不是 openmaic-teacher-deck/1.0，已拒绝导出');
  }
  if (!Array.isArray(source.slides) || source.slides.length < 1 || source.slides.length > 60) {
    throw new Error('课件必须包含 1 至 60 页，已拒绝导出');
  }
  const slideIds = new Set();
  const elementIds = new Set();
  source.slides.forEach((slide, slideIndex) => {
    const slideId = String(slide?.id || '');
    if (!slideIdPattern.test(slideId) || slideIds.has(slideId)) {
      throw new Error(`第 ${slideIndex + 1} 页缺少合法且唯一的稳定页面 ID，已拒绝导出`);
    }
    slideIds.add(slideId);
    const canvas = slide?.content?.canvas;
    const elements = canvas?.elements;
    const byRole = canvas?.semanticMap?.byRole;
    if (
      !Array.isArray(elements) ||
      !byRole ||
      typeof byRole !== 'object' ||
      Array.isArray(byRole)
    ) {
      throw new Error(`页面 ${slideId} 缺少完整语义地图，已拒绝导出`);
    }
    const mapped = new Map();
    for (const [role, ids] of Object.entries(byRole)) {
      if (!semanticRoles.has(role) || !Array.isArray(ids) || ids.length < 1) {
        throw new Error(`页面 ${slideId} 的语义地图含有无效角色或空映射，已拒绝导出`);
      }
      for (const rawId of ids) {
        const elementId = String(rawId || '');
        if (mapped.has(elementId)) {
          throw new Error(`页面 ${slideId} 的元素 ${elementId} 在语义地图中重复，已拒绝导出`);
        }
        mapped.set(elementId, role);
      }
    }
    for (const element of elements) {
      const elementId = String(element?.id || '');
      const role = String(element?.semanticRole || '');
      if (!elementIdPattern.test(elementId) || elementIds.has(elementId)) {
        throw new Error(`页面 ${slideId} 含有缺少合法且唯一稳定 ID 的元素，已拒绝导出`);
      }
      elementIds.add(elementId);
      if (!semanticRoles.has(role) || mapped.get(elementId) !== role) {
        throw new Error(`元素 ${elementId} 缺少可信 semanticRole 或语义映射，已拒绝导出`);
      }
    }
    if (mapped.size !== elements.length) {
      throw new Error(`页面 ${slideId} 的语义地图引用了不存在的元素，已拒绝导出`);
    }
  });
}

validateSceneContract(deck);

function canonicalJson(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => canonicalJson(item)).join(',')}]`;
  return `{${Object.keys(value)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`)
    .join(',')}}`;
}

const sourceJsonSha256 = createHash('sha256').update(canonicalJson(deck), 'utf8').digest('hex');
const exportBinding = {
  deckId: String(deck.deckId || ''),
  deckVersion: Number(deck.version || 0),
  sourceJsonSha256,
};
const pptx = new pptxgen();
pptx.layout = 'LAYOUT_WIDE';
pptx.author = '靓中文 · 备课智能体';
pptx.subject = `v4-binding:${Buffer.from(JSON.stringify(exportBinding), 'utf8').toString('base64url')}`;
pptx.title = String(deck.title || '教师课件');
pptx.company = '靓中文 Lit Chinese';
pptx.lang = 'zh-CN';
pptx.theme = {
  headFontFace: 'Microsoft YaHei',
  bodyFontFace: 'Microsoft YaHei',
  lang: 'zh-CN',
};

const slideWidth = 13.333333;
const slideHeight = 7.5;
// 朗读按钮的小喇叭（红底白喇叭，128×128 PNG）。直接放画好的图，不用 sharp 从 SVG 现画，
// 省掉 sharp 这个要下载原生程序的依赖。
const speakerCover = 'data:image/png;base64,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';

function cssColor(value, fallback = '14231F') {
  const match = String(value || '').match(/#?([0-9a-fA-F]{6})/);
  return (match?.[1] || fallback).toUpperCase();
}

function decodeNumericEntity(match, digits, radix) {
  const codePoint = Number.parseInt(digits, radix);
  if (
    !Number.isInteger(codePoint) ||
    codePoint < 0 ||
    codePoint > 0x10ffff ||
    (codePoint >= 0xd800 && codePoint <= 0xdfff)
  ) {
    return match;
  }
  return String.fromCodePoint(codePoint);
}

function decodeEntities(value) {
  return value
    .replaceAll('&nbsp;', ' ')
    .replaceAll('&gt;', '>')
    .replaceAll('&lt;', '<')
    .replaceAll('&quot;', '"')
    .replaceAll('&apos;', "'")
    .replaceAll('&#39;', "'")
    .replace(/&#x([0-9a-f]+);/gi, (match, digits) =>
      decodeNumericEntity(match, digits, 16),
    )
    .replace(/&#([0-9]+);/g, (match, digits) =>
      decodeNumericEntity(match, digits, 10),
    )
    .replaceAll('&amp;', '&');
}

function plainRichText(value) {
  return decodeEntities(
    String(value || '')
      .replace(/<\s*br\s*\/?\s*>/gi, '\n')
      .replace(/<\/\s*(?:div|p|li|h[1-6])\s*>/gi, '\n')
      .replace(/<script\b[^>]*>.*?<\/script>/gis, '')
      .replace(/<style\b[^>]*>.*?<\/style>/gis, '')
      .replace(/<[^>]+>/g, ''),
  ).trim();
}

function richFontSize(element, fallback = 18) {
  const explicitPt = Number(element?.fontSizePt);
  if (Number.isFinite(explicitPt) && explicitPt > 0) {
    return Math.max(8, Math.min(explicitPt, 180));
  }
  const raw = String(element?.content || '');
  const pointMatch = raw.match(/font-size\s*:\s*([0-9.]+)pt/i);
  if (pointMatch) return Math.max(8, Math.min(Number(pointMatch[1]), 180));
  const pixelMatch = raw.match(/font-size\s*:\s*([0-9.]+)px/i);
  const pixels = pixelMatch ? Number(pixelMatch[1]) : fallback / 0.75;
  return Math.max(8, Math.min(pixels, 240)) * 0.75;
}

function richTextAlign(value) {
  const match = String(value || '').match(/text-align\s*:\s*(left|center|right)/i);
  return match ? match[1].toLowerCase() : 'left';
}

function richFontWeight(value) {
  const match = String(value || '').match(/font-weight\s*:\s*([0-9]+|bold)/i);
  if (!match) return false;
  return match[1].toLowerCase() === 'bold' || Number(match[1]) >= 650;
}

function richColor(value, fallback = '14231F') {
  const match = String(value || '').match(/color\s*:\s*(#[0-9a-fA-F]{6})/i);
  return cssColor(match?.[1], fallback);
}

function dataUriExtension(src, explicitExt, type) {
  const normalized = String(explicitExt || '')
    .toLowerCase()
    .replace(/^\./, '');
  const aliases = {
    'x-wav': 'wav',
    wave: 'wav',
    wav: 'wav',
    mpeg: 'mp3',
    mp3: 'mp3',
    'mp4a-latm': 'm4a',
    mp4: type === 'audio' ? 'm4a' : 'mp4',
    'x-m4a': 'm4a',
    aac: 'aac',
    ogg: 'ogg',
    flac: 'flac',
    aiff: 'aiff',
  };
  if (aliases[normalized]) return aliases[normalized];
  const mimeSubtype = String(src || '')
    .match(/^data:[^/]+\/([^;,]+)/i)?.[1]
    ?.toLowerCase();
  return aliases[mimeSubtype] || (type === 'audio' ? 'mp3' : 'mp4');
}

function elementIdentity(element, slideId) {
  const elementId = String(element?.id || '').trim();
  if (!elementId) {
    throw new Error(`页面 ${slideId} 中存在没有稳定 ID 的元素，已拒绝导出`);
  }
  return {
    objectName: elementId,
    altText: String(element?.name || elementId),
  };
}

function checkedGeometry(element, viewport, canvasHeight, slideId) {
  const left = Number(element.left);
  const top = Number(element.top);
  const width = Number(element.width);
  const height = Number(element.height);
  const values = [left, top, width, height];
  if (!values.every(Number.isFinite)) {
    throw new Error(`元素 ${element.id || ''} 的位置或尺寸不是有效数字，已拒绝导出`);
  }
  if (width <= 0 || height <= 0) {
    throw new Error(`元素 ${element.id || ''} 的宽度或高度不是正数，已拒绝导出`);
  }
  const tolerance = 0.001;
  if (
    left < -tolerance ||
    top < -tolerance ||
    left + width > viewport + tolerance ||
    top + height > canvasHeight + tolerance
  ) {
    throw new Error(`页面 ${slideId} 的元素 ${element.id || ''} 超出画布，已拒绝导出`);
  }
  return {
    x: (left / viewport) * slideWidth,
    y: (top / canvasHeight) * slideHeight,
    w: (width / viewport) * slideWidth,
    h: (height / canvasHeight) * slideHeight,
  };
}

function chartDefinition(element) {
  const data = element?.data;
  const labels = Array.isArray(data?.labels) ? data.labels.map((item) => String(item)) : [];
  const legends = Array.isArray(data?.legends) ? data.legends.map((item) => String(item)) : [];
  const series = Array.isArray(data?.series) ? data.series : [];
  if (!labels.length || !series.length || series.length !== legends.length) {
    throw new Error(`图表元素 ${element.id || ''} 缺少完整的标签、图例或数据系列，已拒绝导出`);
  }
  const normalizedSeries = series.map((values, index) => {
    if (!Array.isArray(values) || values.length !== labels.length) {
      throw new Error(
        `图表元素 ${element.id || ''} 的第 ${index + 1} 个数据系列长度不正确，已拒绝导出`,
      );
    }
    const numbers = values.map(Number);
    if (!numbers.every(Number.isFinite)) {
      throw new Error(`图表元素 ${element.id || ''} 含有无效数值，已拒绝导出`);
    }
    return {
      name: legends[index],
      labels,
      values: numbers,
    };
  });

  const chartType = String(element.chartType || '');
  const typeMap = {
    bar: pptx.ChartType.bar,
    column: pptx.ChartType.bar,
    line: pptx.ChartType.line,
    pie: pptx.ChartType.pie,
    ring: pptx.ChartType.doughnut,
    area: pptx.ChartType.area,
    radar: pptx.ChartType.radar,
  };
  if (!typeMap[chartType]) {
    throw new Error(
      `图表元素 ${element.id || ''} 的类型 ${chartType || '空'} 暂不支持，已明确拒绝导出`,
    );
  }
  return {
    type: typeMap[chartType],
    data: normalizedSeries,
    options: {
      barDir: chartType === 'column' ? 'bar' : 'col',
      catAxisLabelFontFace: 'Microsoft YaHei',
      valAxisLabelFontFace: 'Microsoft YaHei',
      showLegend: normalizedSeries.length > 1,
      showTitle: false,
      showValue: true,
      showCategoryName: chartType === 'pie' || chartType === 'ring',
      lineSize: 2,
      lineDataSymbol: element.options?.lineSmooth ? 'circle' : 'none',
      showLine: true,
      holeSize: chartType === 'ring' ? 55 : undefined,
      showCatName: chartType === 'pie' || chartType === 'ring',
      chartColors: Array.isArray(element.themeColors)
        ? element.themeColors.map((color) => cssColor(color)).filter(Boolean)
        : undefined,
      ...(element.options?.stack ? { barGrouping: 'stacked' } : {}),
    },
  };
}

for (const slideRecord of deck.slides || []) {
  const slideId = String(slideRecord?.id || '').trim();
  if (!slideId) throw new Error('课件中存在没有稳定 ID 的页面，已拒绝导出');
  const canvas = slideRecord?.content?.canvas || {};
  const viewport = Number(canvas.viewportSize || 1000);
  const ratio = Number(canvas.viewportRatio || 16 / 9);
  if (!Number.isFinite(viewport) || viewport <= 0 || !Number.isFinite(ratio) || ratio <= 0) {
    throw new Error(`页面 ${slideId} 的画布尺寸无效，已拒绝导出`);
  }
  const canvasHeight = viewport / ratio;
  const slide = pptx.addSlide();
  slide.background = {
    color: cssColor(canvas.background?.color || canvas.theme?.backgroundColor, 'F6F1E8'),
  };

  for (const element of canvas.elements || []) {
    if (!element || typeof element !== 'object') continue;
    const { x, y, w, h } = checkedGeometry(element, viewport, canvasHeight, slideId);
    const identity = elementIdentity(element, slideId);
    const type = String(element.type || '');

    if (type === 'text') {
      const text = plainRichText(element.content);
      if (!text) {
        throw new Error(`文字元素 ${element.id} 没有可导出的文字，已拒绝导出`);
      }
      const textOptions = {
        x,
        y,
        w,
        h,
        margin: 0.04,
        breakLine: false,
        // PptxGenJS accepts its canonical "middle" value and serializes it
        // to OOXML's `ctr`.  The legacy PPTist alias `mid` leaked into the
        // exported package and made standards-based PPTX readers reject an
        // otherwise valid deck.
        valign: 'middle',
        align: richTextAlign(element.content),
        fontFace: String(element.defaultFontName || canvas.theme?.fontName || 'Microsoft YaHei'),
        fontSize: richFontSize(element),
        bold: richFontWeight(element.content),
        color: richColor(element.content, cssColor(element.defaultColor, '14231F')),
        ...(element.slotPolicy ? {} : { fit: 'shrink' }),
        objectName: identity.objectName,
      };
      if (element.fill) {
        textOptions.fill = { color: cssColor(element.fill, 'FFFFFF') };
        textOptions.line = { color: cssColor(element.fill, 'FFFFFF'), transparency: 100 };
      }
      slide.addText(text, textOptions);
    } else if (type === 'image') {
      const src = String(element.src || '');
      if (!src.startsWith('data:image/') || !src.includes(';base64,')) {
        throw new Error(`图片元素 ${element.id || ''} 没有可离线嵌入的数据`);
      }
      slide.addImage({
        data: src,
        x,
        y,
        w,
        h,
        ...identity,
        // 模板引擎的配图框按 cover 裁切，避免比例不符时拉伸变形。
        // 图库里的图标（OpenMoji、ARASAAC）是 contain：按原比例放进框里，不拉伸（不处理 contain 的话，图标会被拉变形）。
        ...(String(element.fit || '') === 'cover' ? { sizing: { type: 'cover', w, h } }
          : String(element.fit || '') === 'contain' ? { sizing: { type: 'contain', w, h } } : {}),
      });
    } else if (type === 'audio' || type === 'video') {
      const src = String(element.src || '');
      if (!src.startsWith(`data:${type}/`) || !src.includes(';base64,')) {
        throw new Error(`${type} 元素 ${element.id || ''} 没有可离线嵌入的数据`);
      }
      slide.addMedia({
        type,
        data: src,
        extn: dataUriExtension(src, element.ext, type),
        objectName: identity.objectName,
        cover: type === 'audio' ? speakerCover : undefined,
        x,
        y,
        w: type === 'audio' ? 0.42 : Math.max(w, 0.6),
        h: type === 'audio' ? 0.42 : Math.max(h, 0.45),
      });
    } else if (type === 'shape') {
      const fillNone = String(element.fill || '').trim().toLowerCase() === 'none';
      const outline = element.outline && typeof element.outline === 'object' ? element.outline : null;
      const radiusPx = Number(element.radius);
      const shapeOptions = {
        x,
        y,
        w,
        h,
        objectName: identity.objectName,
        rectRadius: Number.isFinite(radiusPx)
          ? Math.max(0, Math.min(radiusPx, 60)) / 96
          : 0.05,
        fill: fillNone
          ? { color: 'FFFFFF', transparency: 100 }
          : { color: cssColor(element.fill, 'FFFFFF') },
        line: outline?.color
          ? {
              color: cssColor(outline.color, 'D9DDD9'),
              width: Math.max(Number(outline.width || 1) * 0.75, 0.5),
              ...(String(outline.style || '').toLowerCase() === 'dashed'
                ? { dashType: 'dash' }
                : {}),
            }
          : { color: 'D9DDD9', width: 1 },
      };
      if (String(outline?.style || '').toLowerCase() === 'none') {
        shapeOptions.line = { color: 'FFFFFF', transparency: 100 };
      }
      slide.addShape(
        shapeOptions.rectRadius > 0 ? pptx.ShapeType.roundRect : pptx.ShapeType.rect,
        shapeOptions,
      );
    } else if (type === 'line') {
      slide.addShape(pptx.ShapeType.line, {
        x,
        y,
        w,
        h: Math.max(h, 0.01),
        objectName: identity.objectName,
        line: {
          color: cssColor(element.color || element.fill, '14231F'),
          width: Math.max(Number(element.widthPx || 1), 1),
          ...(String(element.style || '').toLowerCase() === 'dashed' ? { dashType: 'dash' } : {}),
        },
      });
    } else if (type === 'table') {
      const rows = Array.isArray(element.data)
        ? element.data.map((row) =>
            (Array.isArray(row) ? row : []).map((cell) => {
              const style = cell?.style && typeof cell.style === 'object' ? cell.style : {};
              return {
                text: String(cell?.text || ''),
                options: {
                  bold: Boolean(style.bold),
                  color: cssColor(style.color, '14231F'),
                  fill: {
                    color: cssColor(style.backcolor || style.backgroundColor, 'FFFFFF'),
                  },
                  fontSize: Math.max(Number(style.fontSizePt || style.fontsize || 16), 8),
                  align: ['left', 'right', 'center'].includes(String(style.align))
                    ? String(style.align)
                    : 'center',
                  valign: 'middle',
                  colspan: Math.max(Number(cell?.colspan || 1), 1),
                  rowspan: Math.max(Number(cell?.rowspan || 1), 1),
                  margin: 0.03,
                },
              };
            }),
          )
        : [];
      if (rows.length && rows.some((row) => row.length)) {
        const fractions = Array.isArray(element.colWidths) ? element.colWidths : [];
        slide.addTable(rows, {
          x,
          y,
          w,
          h,
          objectName: identity.objectName,
          colW:
            fractions.length > 0
              ? fractions.map((fraction) => Math.max(Number(fraction || 0) * w, 0.08))
              : undefined,
          rowH: h / rows.length,
          border: {
            type: 'solid',
            color: cssColor(element.outline?.color, 'A0AEC0'),
            pt: Math.max(Number(element.outline?.width || 1), 0.5),
          },
          fontFace: String(canvas.theme?.fontName || 'Microsoft YaHei'),
          color: '14231F',
          fill: 'FFFFFF',
          margin: 0.03,
        });
      } else {
        throw new Error(`表格元素 ${element.id} 没有可导出的单元格，已拒绝导出`);
      }
    } else if (type === 'chart') {
      const chart = chartDefinition(element);
      slide.addChart(chart.type, chart.data, {
        x,
        y,
        w,
        h,
        objectName: identity.objectName,
        altText: identity.altText,
        ...chart.options,
      });
    } else {
      throw new Error(`元素 ${element.id} 的类型 ${type || '空'} 暂不支持，已明确拒绝导出`);
    }
  }

  const notes = String(canvas.script || '').trim();
  if (notes) slide.addNotes(notes);
}

await pptx.writeFile({ fileName: outputPath, compression: true });
