/*
 * 书页预览与文件下载 · 浏览器这一半。
 *
 * 一、下载（生成的 Word、PDF 等各类文件要能下载）
 *   - 交付文件卡片（智能体用 present 交给学生的文件）上加“下载”：走 /api/beike.download，只认这个会话交付过的文件；
 *   - 右侧文件预览的顶栏、以及“这个文件预览不了”的空白页上加“下载”：走 dsh 自带的 /api/file。
 * 二、书页预览（回答里的书点了要能预览）
 *   页面右侧浮出一个阅读面板：书名、身份标签、书上第几页，这一页的原文，引的那段标出来；能前后翻页、看目录。
 *   打开的地方：
 *   - 思维链卡片里的原话出处（chain-cards 插件发 beike:open-book 事件）；
 *   - 回答正文里的“《书名》第 N 页”“《书名》”：只标书库里真有、对得准的书。不改 dsh 的页面结构——
 *     用浏览器的“高亮范围”（CSS Custom Highlight）画成蓝色虚下划线，点击时按坐标判断点到了哪一处。
 *     浏览器不支持这个功能时，正文不标，卡片里的出处照样能点。
 * 只用 dsh 的主题变量（--dsw-alias-*）和 dsh 共享给插件的界面零件，不改 dsh 源码。
 */
window.__ModuleLoader__.load({
  id: '@beike/dsh-client-ui-beike-reader',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    let P = {}
    try { P = require('@deepseek-ai/dsh-client-ui-primitives') } catch (_error) { /* 拿不到就不画图标，按钮照样能用 */ }

    const EVENT = 'beike:open-book'
    const HL = 'beike-cite'
    // 回答正文：assistant-step 里去掉“思考”那一块
    const SCOPE = '[data-chat-flow-kind="assistant-step"]:not([data-chat-group-part="reasoning"])'
    const SKIP = 'pre, code, a, button, textarea, input, [contenteditable="true"], .bkc-bookmark, .bkr-panel'
    // 《书名》，后面十几个字以内跟着页码（第 N 页、第 N—M 页、书 N 页、p. N、（N 页））就连页码一起标
    const CITE = /《([^《》\n]{2,40})》(?:[^《》。！？!?\n]{0,14}?(?:第\s*(\d{1,4})\s*(?:[-—–~至到]\s*\d{1,4}\s*)?页|书\s*(\d{1,4})\s*页|[Pp]\.\s*(\d{1,4})|（(\d{1,4})\s*页）))?/g
    const SCAN_MS = 600

    const api = (path) => new URL(path, document.baseURI).href

    // ── 阅读面板的状态 ─────────────────────────────────────────
    const reader = (() => {
      let state = { open: false }
      const listeners = new Set()
      return {
        get: () => state,
        set(patch) { state = Object.assign({}, state, patch); listeners.forEach(fn => fn()) },
        subscribe(fn) { listeners.add(fn); return () => { listeners.delete(fn) } },
      }
    })()
    let loadSeq = 0

    async function fetchBook(query) {
      const params = new URLSearchParams()
      Object.keys(query).forEach((k) => {
        const v = query[k]
        if (v !== undefined && v !== null && v !== '') params.set(k, String(v))
      })
      const res = await fetch(api('api/beike.book?' + params), { credentials: 'same-origin' })
      return res.json()
    }

    /** 打开书页：先按段落编号；编号对不上（地图引文等）就按书名和页码。 */
    async function openBook(detail) {
      if (!detail || (!detail.hit && !detail.book)) return
      const mine = ++loadSeq
      reader.set({ open: true, loading: true, error: null })
      try {
        let data = detail.hit ? await fetchBook({ hit: detail.hit }) : null
        if ((!data || !data.ok) && detail.book) {
          data = await fetchBook({ book: detail.book, page: detail.page, pdf: detail.pdf })
        }
        if (mine !== loadSeq) return
        reader.set(data && data.ok ? { loading: false, data } : { loading: false, error: (data && data.error) || '没打开这一页' })
      } catch (_error) {
        if (mine === loadSeq) reader.set({ loading: false, error: '没连上服务器，稍后再试' })
      }
    }
    const close = () => reader.set({ open: false })

    // ── 阅读面板 ──────────────────────────────────────────────
    function PageView({ d }) {
      return h(React.Fragment, null,
        d.note ? h('div', { className: 'bkr-hint' }, d.note) : null,
        d.passages.length ? null : h('div', { className: 'bkr-empty' }, '这一页没有正文。'),
        d.passages.map(p => h('section', {
          key: p.hit_id, className: 'bkr-passage', 'data-target': p.target ? '' : undefined,
        },
        (p.heading || p.label) ? h('div', { className: 'bkr-where' },
          p.heading ? h('span', null, p.heading) : null,
          p.label ? h('span', { className: 'bkr-label' }, p.label) : null) : null,
        h('div', { className: p.kind === 'table' ? 'bkr-quote bkr-table' : 'bkr-quote' }, p.quote))))
    }

    function TocView({ d }) {
      if (!d.toc.length) return h('div', { className: 'bkr-empty' }, '这本书没有整理出目录。')
      return h('ol', { className: 'bkr-toc' }, d.toc.map((n, i) => h('li', { key: i, style: { paddingLeft: n.level * 14 } },
        h('button', {
          type: 'button', className: 'bkr-toc-go',
          onClick: () => openBook({ book: d.book.book_id, pdf: n.pdf }),
        }, h('span', null, n.title),
        h('small', null, n.page ? (n.page_end && n.page_end !== n.page ? '书 ' + n.page + '—' + n.page_end + ' 页' : '书 ' + n.page + ' 页') : '')),
        n.summary ? h('div', { className: 'bkr-sum' }, '摘要（模型所写）：' + n.summary) : null)))
    }

    function ReaderPanel() {
      const s = React.useSyncExternalStore(reader.subscribe, reader.get)
      const body = React.useRef(null)
      React.useEffect(() => {
        if (!s.open) return undefined
        const onKey = (e) => { if (e.key === 'Escape') close() }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
      }, [s.open])
      React.useEffect(() => {
        const el = body.current
        if (!el) return
        const target = el.querySelector('[data-target]')
        if (target) target.scrollIntoView({ block: 'center' })
        else el.scrollTop = 0
      }, [s.data])
      if (!s.open) return null
      const d = s.data
      const book = d && d.book
      const where = d ? (d.kind === 'page' ? (d.page ? '书 ' + d.page + ' 页' : 'PDF 第 ' + d.pdf_page + ' 页') : '目录') : ''
      return h('aside', { className: 'bkr-panel', role: 'dialog', 'aria-label': '书页预览' },
        h('header', { className: 'bkr-head' },
          h('div', { className: 'bkr-title' },
            h('div', { className: 'bkr-book' }, book ? '《' + book.title + '》' : '书页预览'),
            book ? h('div', { className: 'bkr-meta' },
              book.label ? h('span', { className: 'bkr-label' }, book.label) : null,
              h('span', null, where)) : null),
          h('button', { type: 'button', className: 'bkr-close', onClick: close, 'aria-label': '关闭', title: '关闭（Esc）' }, '×')),
        book ? h('div', { className: 'bkr-note' }, [book.verification, book.excerpt].filter(Boolean).join('；')) : null,
        h('div', { className: 'bkr-body', ref: body },
          s.loading ? h('div', { className: 'bkr-empty' }, '正在翻书……')
            : s.error ? h('div', { className: 'bkr-empty' }, s.error)
              : d && d.kind === 'toc' ? h(TocView, { d })
                : d && d.kind === 'page' ? h(PageView, { d }) : null),
        d && d.kind === 'page' && !s.loading ? h('footer', { className: 'bkr-foot' },
          h('button', { type: 'button', disabled: !d.prev, onClick: () => openBook({ book: book.book_id, pdf: d.prev.pdf_page }) },
            '‹ 上一页' + (d.prev && d.prev.printed_page ? '（' + d.prev.printed_page + '）' : '')),
          h('button', { type: 'button', onClick: () => openBook({ book: book.book_id }) }, '目录'),
          h('button', { type: 'button', disabled: !d.next, onClick: () => openBook({ book: book.book_id, pdf: d.next.pdf_page }) },
            '下一页' + (d.next && d.next.printed_page ? '（' + d.next.printed_page + '）' : '') + ' ›')) : null)
    }

    // ── 下载 ──────────────────────────────────────────────────
    function DownloadIcon() {
      return P.IconDownloadOutlineRegular ? h(P.IconDownloadOutlineRegular, { size: 16 }) : null
    }
    /** 交付卡片：dsh 给的 actionUrl 带着会话、事件序号、第几个文件，换成下载接口。 */
    function CardDownload(props) {
      let href = null
      try {
        const from = new URL(props.actionUrl, document.baseURI).searchParams
        const q = new URLSearchParams()
        ;['sessionId', 'seq', 'index'].forEach(k => q.set(k, from.get(k) || ''))
        href = api('api/beike.download?' + q)
      } catch (_error) {
        return null
      }
      return h('a', {
        className: 'bkr-dl', href, download: '', title: '下载到本机', 'aria-label': '下载',
        onClick: e => e.stopPropagation(),
      }, h(DownloadIcon), h('span', null, '下载'))
    }
    /** 文件预览：顶栏和预览不了的空白页都给绝对路径，走 dsh 自带的 /api/file。 */
    function PathDownload(props, big) {
      const path = props.absolutePath
      if (!path) return null
      const name = path.split(/[\\/]/).pop()
      return h('a', {
        className: big ? 'bkr-dl bkr-dl-big' : 'bkr-dl', href: api('api/file?path=' + encodeURIComponent(path)),
        download: name, title: '下载 ' + name, 'aria-label': '下载 ' + name,
      }, h(DownloadIcon), h('span', null, big ? '下载这个文件' : '下载'))
    }
    const HeaderDownload = props => PathDownload(props, false)
    const EmptyDownload = props => PathDownload(props, true)

    // ── PPT 工作区的大纲：逐页列出，学生点“确认大纲并开始做”才算确认 ──────────
    // 智能体没有确认的工具，确认只能在这里点。点了以后替学生发一句开工的话。
    // 两处都画：
    //   - 输入框上方（conversation.input.dock）：PPT 模式的会话里，大纲待确认就一直显示，确认了就收起。
    //     dsh 在一轮回答结束后会把这一轮的工具卡片收进“用时 N 秒”里，只画在工具卡片上学生看不见。
    //   - 工具卡片（ppt_outline 的结果）：展开“用时 N 秒”能看到，留作这一版大纲的记录。
    const OUTLINE_TOOL = 'mcp__beike_lookup__ppt_outline'
    const PPT_PRESET = 'beike-ppt'
    const START_LINE = '大纲确认了，开始逐页做吧。'
    const OUTLINE_CHANGED = 'beike:ppt-outline'   // 出了新大纲、或大纲刚确认：两处各自再问一次服务器
    const LESSON_CHANGED = 'beike:lesson-changed'   // 小工具里改了这节课的词表（beike-toolbox 发出来）
    // 课件、打印素材的接口都要带上眼前这个对话：服务器按它找是“我的备课”里的哪节课。
    // 输入框上方的两条（PptBar、PrintBar）画的时候记下来，抽屉、小图这些不跟着会话的地方用它
    let seatSession = ''
    const withSession = (path, sessionId) => api(path + (path.includes('?') ? '&' : '?') + 'session=' + encodeURIComponent(sessionId || seatSession || ''))
    function resultText(block) {
      return ((block && block.content) || []).filter(b => b && b.type === 'text').map(b => b.text).join('\n')
    }
    function parseJson(raw) {
      try { const v = JSON.parse(raw); return v && typeof v === 'object' ? v : null } catch (_e) { return null }
    }
    function fetchOutlineStatus(sessionId) {
      return fetch(withSession('api/beike.ppt-status', sessionId), { credentials: 'same-origin' }).then(r => r.json())
        .then(s => (s && s.ok && s.outline ? s.outline : null))
    }
    async function confirmOutline(outlineId, sha256, sessionId) {
      const r = await fetch(api('api/beike.ppt-confirm'), {
        method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ outline_id: outlineId, sha256, session: sessionId || seatSession }),
      })
      return r.json()
    }
    function startPages(inputActions) {
      window.dispatchEvent(new CustomEvent(OUTLINE_CHANGED))
      if (inputActions && typeof inputActions.setDraft === 'function' && typeof inputActions.submit === 'function') {
        inputActions.setDraft(START_LINE)
        inputActions.submit()
      }
    }
    function outlineHead(outline, extra) {
      return h('div', { className: 'bkr-outline-head' },
        h('b', null, '课件大纲'), h('span', null, '《' + (outline.title || '') + '》'),
        outline.theme && outline.theme.label ? h('span', { className: 'bkr-label' }, outline.theme.label + '主题') : null,
        h('span', { className: 'bkr-muted' }, outline.pages.length + ' 页'), extra || null)
    }
    function outlinePages(pages) {
      return h('ol', { className: 'bkr-outline-pages' }, pages.map(p => h('li', { key: p.page },
        h('span', { className: 'bkr-outline-no' }, p.page),
        h('span', { className: 'bkr-outline-type' }, p.label),
        h('span', { className: 'bkr-outline-title' }, p.title, p.needs_image ? h('em', null, ' · 配图') : null,
          p.kept ? h('em', { className: 'bkr-kept' }, ' · 沿用已做好的') : null,
          p.purpose ? h('small', null, p.purpose) : null))))
    }
    /** 确认按钮和旁边的说明；busy、error 由调用方管 */
    function confirmBar(st, onConfirm) {
      return h(React.Fragment, null,
        h('button', { type: 'button', className: 'bkr-confirm', disabled: st.busy, onClick: onConfirm },
          st.busy ? '确认中……' : '确认大纲并开始做'),
        h('span', { className: 'bkr-muted' }, '要改就直接告诉智能体改哪几页，改完会出新的大纲。'),
        st.error ? h('span', { className: 'bkr-err' }, st.error) : null)
    }

    function OutlineCard(props) {
      const { phase, block, inputActions } = props
      const text = React.useMemo(() => (phase === 'result' ? resultText(block) : ''), [phase, block])
      const data = React.useMemo(() => (phase === 'result' && !block.isError ? parseJson(text) : null), [phase, block, text])
      const [st, setSt] = React.useState({ checked: false, current: null, confirmed: false, busy: false, error: null })
      const [tick, setTick] = React.useState(0)
      const outlineId = data && data.outline_id
      React.useEffect(() => {
        if (!outlineId) return undefined
        const again = () => setTick(t => t + 1)
        window.addEventListener(OUTLINE_CHANGED, again)
        return () => window.removeEventListener(OUTLINE_CHANGED, again)
      }, [outlineId])
      React.useEffect(() => {
        if (!outlineId) return undefined
        let alive = true
        fetchOutlineStatus(props.sessionId).then((cur) => {
          if (!alive) return
          setSt(x => Object.assign({}, x, { checked: true, current: cur ? cur.outline_id : null,
            confirmed: Boolean(cur && cur.outline_id === outlineId && cur.status === 'confirmed') }))
        }).catch(() => { if (alive) setSt(x => Object.assign({}, x, { checked: true })) })
        return () => { alive = false }
      }, [outlineId, tick])
      React.useEffect(() => {   // 新大纲一出来，输入框上方马上显示（不用等这一轮做完）
        if (outlineId) window.dispatchEvent(new CustomEvent(OUTLINE_CHANGED, { detail: { outlineId, from: 'card' } }))
      }, [outlineId])
      if (phase !== 'result') return h('div', { className: 'bkr-outline bkr-muted' }, '正在拟课件大纲……')
      if (block.isError || !data || !Array.isArray(data.pages)) {
        return h('div', { className: 'bkr-outline' }, h('span', { className: 'bkr-err' }, '大纲没存成：' + String(text).split('\n')[0]))
      }
      const stale = st.checked && st.current && st.current !== outlineId
      const confirm = async () => {
        setSt(x => Object.assign({}, x, { busy: true, error: null }))
        try {
          const out = await confirmOutline(outlineId, data.sha256)
          if (!out.ok) { setSt(x => Object.assign({}, x, { busy: false, error: out.error || '确认没成功' })); return }
          setSt(x => Object.assign({}, x, { busy: false, confirmed: true, current: outlineId }))
          startPages(inputActions)
        } catch (_e) {
          setSt(x => Object.assign({}, x, { busy: false, error: '没连上服务器，请再点一次' }))
        }
      }
      return h('div', { className: 'bkr-outline' },
        outlineHead(data),
        outlinePages(data.pages),
        h('div', { className: 'bkr-outline-foot' },
          stale ? h('span', { className: 'bkr-muted' }, '这份大纲已经换成新的了，请看最新的大纲。')
            : st.confirmed ? h('span', { className: 'bkr-ok' }, '✓ 大纲已确认，智能体会一页一页做。')
              : confirmBar(st, confirm)))
    }

    function keptTip(outline) {
      const kept = Array.isArray(outline.kept) ? outline.kept.length : 0
      const todo = outline.pages.length - kept
      if (!kept) return '课件大纲等你确认：看过没问题就点下面的按钮，智能体会一页一页做。'
      return '课件大纲等你确认：确认后沿用已做好的 ' + kept + ' 页（连配图、朗读），'
        + (todo ? '只做改动的 ' + todo + ' 页。' : '不用再做，直接导出。')
    }

    // ── 页面小图：用做课件的同一份页面数据直接在浏览器里画（不用等导出、不用下载 PPTX）────────
    const CANVAS_W = 1000
    const CANVAS_H = 562.5
    const PT = 1000 / 960   // 页面宽 1000 个单位 = 导出时的宽屏 13.33 英寸 = 960 磅（pptkit/export 用 LAYOUT_WIDE）
    const SAFE_TAGS = new Set(['P', 'SPAN', 'BR', 'B', 'STRONG', 'I', 'EM', 'U', 'SUP', 'SUB', 'RUBY', 'RT', 'RP', 'DIV', 'UL', 'OL', 'LI'])
    const SAFE_STYLE = /^(font-size|font-weight|font-style|font-family|color|text-align|line-height|letter-spacing|text-decoration|vertical-align|margin(-[a-z]+)?|padding(-[a-z]+)?|background-color|white-space)$/
    const FONTS = {
      SimSun: 'SimSun, "Songti SC", STSong, serif', 宋体: 'SimSun, "Songti SC", STSong, serif',
      KaiTi: 'KaiTi, "Kaiti SC", STKaiti, serif', 楷体: 'KaiTi, "Kaiti SC", STKaiti, serif',
      'Times New Roman': '"Times New Roman", Times, serif',
    }
    const fontStack = name => FONTS[name] || '"Microsoft YaHei", "PingFang SC", "Heiti SC", sans-serif'
    /** 页面文字是模板排好的 HTML：只留排版用的标签和样式，磅换成页面单位 */
    function safeHtml(raw) {
      const doc = new DOMParser().parseFromString('<div>' + String(raw || '') + '</div>', 'text/html')
      const root = doc.body.firstChild
      const clean = (node) => {
        for (const child of Array.from(node.childNodes)) {
          if (child.nodeType === 3) continue
          if (child.nodeType !== 1 || !SAFE_TAGS.has(child.tagName)) {
            child.replaceWith(doc.createTextNode(child.textContent || ''))
            continue
          }
          const style = child.getAttribute('style') || ''
          for (const attr of Array.from(child.attributes)) child.removeAttribute(attr.name)
          const kept = style.split(';').map(d => d.trim()).filter((d) => {
            const k = d.split(':')[0].trim().toLowerCase()
            return k && SAFE_STYLE.test(k) && !/url\(|expression|javascript:/i.test(d)
          }).map(d => d.replace(/(\d+(?:\.\d+)?)pt/g, (_m, n) => (Number(n) * PT).toFixed(1) + 'px'))
          if (kept.length) child.setAttribute('style', kept.join(';'))
          clean(child)
        }
      }
      if (!root) return ''
      clean(root)
      return root.innerHTML
    }
    const colorOf = v => (typeof v === 'string' && /^#[0-9a-fA-F]{3,8}$|^rgba?\([\d\s.,%]+\)$/.test(v) ? v : undefined)
    function slideElement(e) {
      const box = { position: 'absolute', left: e.left + 'px', top: e.top + 'px', width: e.width + 'px', height: e.height + 'px',
        transform: e.rotate ? 'rotate(' + e.rotate + 'deg)' : undefined, boxSizing: 'border-box' }
      const line = o => (o && o.style && o.style !== 'none' ? (o.width || 1) + 'px ' + (o.style === 'dashed' ? 'dashed' : 'solid') + ' ' + (colorOf(o.color) || '#999') : undefined)
      if (e.type === 'text') {
        // 导出时文字框上下居中、四边留 0.04 英寸（约 3 个单位），这里照着画
        return h('div', { key: e.id, className: 'bkr-slide-text', style: Object.assign(box, { color: colorOf(e.defaultColor), fontFamily: fontStack(e.defaultFontName),
          fontSize: (e.fontSizePt || 18) * PT + 'px', background: colorOf(e.fill), padding: '3px' }) },
        h('div', { dangerouslySetInnerHTML: { __html: safeHtml(e.content) } }))
      }
      if (e.type === 'shape') {
        const fill = colorOf(e.fill)
        if (!e.path || /^M 0 0 L 1 0 L 1 1 L 0 1 Z$/.test(e.path)) {
          return h('div', { key: e.id, style: Object.assign(box, { background: fill || 'transparent', borderRadius: (e.radius || 0) + 'px', border: line(e.outline) }) })
        }
        const vb = Array.isArray(e.viewBox) ? e.viewBox : [1, 1]
        return h('svg', { key: e.id, style: box, viewBox: '0 0 ' + vb[0] + ' ' + vb[1], preserveAspectRatio: 'none' },
          h('path', { d: e.path, fill: fill || 'none', stroke: line(e.outline) ? colorOf(e.outline.color) || '#999' : 'none', strokeWidth: 1, vectorEffect: 'non-scaling-stroke' }))
      }
      if (e.type === 'line') {
        const edge = (e.widthPx || 1) + 'px ' + (e.style === 'dashed' ? 'dashed' : 'solid') + ' ' + (colorOf(e.color) || '#999')
        return h('div', { key: e.id, style: Object.assign(box, e.height > e.width ? { width: 0, borderLeft: edge } : { height: 0, borderTop: edge }) })
      }
      if (e.type === 'image') {
        return typeof e.src === 'string' && /^data:image\//.test(e.src)
          ? h('img', { key: e.id, src: e.src, alt: '', style: Object.assign(box, { objectFit: e.fit === 'cover' ? 'cover' : 'contain' }) })
          : h('div', { key: e.id, className: 'bkr-slide-noimg', style: box }, '图')
      }
      if (e.type === 'audio') return h('div', { key: e.id, className: 'bkr-slide-audio', style: box }, '🔊')
      if (e.type === 'table' && Array.isArray(e.data)) {
        const widths = Array.isArray(e.colWidths) ? e.colWidths : []
        return h('table', { key: e.id, className: 'bkr-slide-table', style: Object.assign(box, { borderColor: colorOf(e.outline && e.outline.color) }) },
          h('colgroup', null, widths.map((w, i) => h('col', { key: i, style: { width: (w * 100) + '%' } }))),
          h('tbody', null, e.data.map((row, r) => h('tr', { key: r }, (row || []).map((cell, c) => {
            const st = (cell && cell.style) || {}
            return h('td', { key: c, style: { background: colorOf(st.backcolor), color: colorOf(st.color), fontWeight: st.bold ? 700 : 400,
              textAlign: st.align || 'left', fontSize: (st.fontSizePt || 16) * PT + 'px', borderColor: colorOf(e.outline && e.outline.color) } },
            String((cell && cell.text) || ''))
          })))))
      }
      return null
    }
    function SlidePreview({ slide, width }) {
      const canvas = ((slide && slide.content) || {}).canvas || {}
      const bg = colorOf(canvas.background && canvas.background.color) || '#fff'
      const scale = width / CANVAS_W
      return h('div', { className: 'bkr-slide', style: { width: width + 'px', height: Math.round(CANVAS_H * scale) + 'px' } },
        h('div', { style: { position: 'absolute', left: 0, top: 0, width: CANVAS_W + 'px', height: CANVAS_H + 'px', background: bg,
          transform: 'scale(' + scale + ')', transformOrigin: '0 0' } }, (canvas.elements || []).map(slideElement)))
    }
    const pageCache = new Map()
    function loadPage(page, which, stamp) {
      const key = page + '|' + which + '|' + stamp + '|' + seatSession   // 两节课的课件页码会重
      if (!pageCache.has(key)) {
        pageCache.set(key, fetch(withSession('api/beike.ppt-page?page=' + page + '&which=' + which), { credentials: 'same-origin' })
          .then(r => r.json()).then(d => (d && d.ok ? d.slide : null)).catch(() => null))
      }
      return pageCache.get(key)
    }
    function PageShot({ page, which, stamp, width, onOpen, caption }) {
      const [slide, setSlide] = React.useState(undefined)
      React.useEffect(() => {
        let alive = true
        loadPage(page, which, stamp).then((s) => { if (alive) setSlide(s) })
        return () => { alive = false }
      }, [page, which, stamp])
      return h('button', { type: 'button', className: 'bkr-shot', onClick: onOpen, title: '点开看大图' },
        slide ? h(SlidePreview, { slide, width }) : h('div', { className: 'bkr-shot-empty', style: { width: width + 'px', height: Math.round(width * 0.5625) + 'px' } },
          slide === null ? '看不到这一页' : '正在取……'),
        caption ? h('span', { className: 'bkr-shot-cap' }, caption) : null)
    }
    function ZoomView({ zoom, onClose }) {
      const [which, setWhich] = React.useState(zoom.which)
      React.useEffect(() => {
        const onKey = (e) => { if (e.key === 'Escape') onClose() }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
      }, [onClose])
      const width = Math.min(960, (window.innerWidth || 1000) - 80)
      return h('div', { className: 'bkr-zoom', onClick: onClose },
        h('div', { className: 'bkr-zoom-box', onClick: e => e.stopPropagation() },
          h('div', { className: 'bkr-zoom-bar' },
            h('b', null, '第 ' + zoom.page + ' 页' + (zoom.label ? ' · ' + zoom.label : '')),
            zoom.canCompare ? h(React.Fragment, null,
              h('button', { type: 'button', className: which === 'previous' ? 'on' : '', onClick: () => setWhich('previous') }, '改前'),
              h('button', { type: 'button', className: which === 'current' ? 'on' : '', onClick: () => setWhich('current') }, '改后')) : null,
            h('button', { type: 'button', className: 'bkr-zoom-close', onClick: onClose }, '关闭')),
          h(PageShot, { page: zoom.page, which, stamp: zoom.stamp, width, onOpen: () => {} })))
    }

    // ── 输入框上方：这一轮课件改动（让人看得见：动没动手、改了什么、改完什么样、被哪条规则挡了）──
    // 内容全来自工具自己记的改动记录（ppt_tools.py activity），不靠智能体转述：改了哪几页、改了哪几处（旧→新）、
    // 改前改后的小图；没做成的写原因和挡住它的规则；这一轮一页没动也写出来。
    function groupActivity(items) {
      const pages = new Map()
      const others = []
      for (const it of items || []) {
        if (it.kind === 'page' && typeof it.page === 'number') {
          const g = pages.get(it.page) || { page: it.page, label: it.label, title: it.title, fails: [], last: null, isNew: false }
          if (it.ok) { g.last = it; if (it.action === 'new') g.isNew = true } else g.fails.push(it)
          if (it.label) g.label = it.label
          if (it.title) g.title = it.title
          pages.set(it.page, g)
        } else others.push(it)
      }
      return { pages: Array.from(pages.values()).sort((a, b) => a.page - b.page), others }
    }
    function otherLine(it) {
      if (it.kind === 'outline') return '拟了新大纲（第 ' + it.version + ' 版，' + it.pages + ' 页）' + (it.kept && it.kept.length ? '，确认后沿用 ' + it.kept.length + ' 页' : '')
      if (it.kind === 'confirm') return '你确认了大纲（第 ' + it.version + ' 版）'
      if (it.kind === 'export') return it.ok ? '导出了 ' + it.file + (it.complete ? '' : '（未完成稿）') : '导出没通过检查：' + it.reason
      return null
    }
    function PageChange({ g, onZoom }) {
      const last = g.last
      const head = '第 ' + g.page + ' 页' + (g.label ? ' · ' + g.label : '') + (g.title ? '《' + g.title + '》' : '')
      const reasons = Array.from(new Set(g.fails.map(f => plainNote(f.reason) + (f.rule ? '（' + f.rule + '）' : ''))))
      let status
      if (!last) status = h('span', { className: 'bkr-err' }, '没做成')
      else if (g.isNew) status = h('span', { className: 'bkr-ok' }, '新做的')
      else if (last.action === 'media') status = h('span', { className: 'bkr-ok' }, '补了配图、朗读（文字没动）')
      else if (last.action === 'words') status = h('span', { className: 'bkr-ok' }, '按新词表换了拼音、英文（别的没动）')
      else if (last.changes && last.changes.length) status = h('span', { className: 'bkr-ok' }, '改了 ' + last.changes.length + ' 处')
      else status = h('span', { className: 'bkr-muted' }, '重做了，内容没变')
      const stamp = last ? last.ts : 0
      const compare = Boolean(last && !g.isNew)
      return h('li', { className: 'bkr-change' },
        h('div', { className: 'bkr-change-head' }, h('b', null, head), status,
          g.fails.length ? h('span', { className: 'bkr-muted' }, (last ? '（之前被挡回 ' : '（试了 ') + g.fails.length + ' 次）') : null),
        reasons.length ? h('ul', { className: 'bkr-change-fails' }, reasons.map((r, i) => h('li', { key: i }, (last ? '被挡回过：' : '没做成：') + r))) : null,
        last && !g.isNew && last.changes && last.changes.length ? h('ul', { className: 'bkr-change-list' }, last.changes.slice(0, 6).map((c, i) => h('li', { key: i },
          h('span', { className: 'bkr-change-where' }, c.where + '：'),
          c.before ? h('del', null, c.before) : h('em', null, '（原来没有）'), ' → ',
          c.after ? h('ins', null, c.after) : h('em', null, '（删掉了）')))) : null,
        last && last.changes && last.changes.length > 6 ? h('div', { className: 'bkr-muted' }, '还有 ' + (last.changes.length - 6) + ' 处，点小图看整页') : null,
        last && ((last.media && last.media.length) || (last.warnings && last.warnings.length))
          ? h('div', { className: 'bkr-muted' }, plainNotes((last.media || []).concat(last.warnings || [])).join('；')) : null,
        last ? h('div', { className: 'bkr-change-shots' },
          compare ? h(PageShot, { page: g.page, which: 'previous', stamp, width: 168, caption: '改前',
            onOpen: () => onZoom({ page: g.page, label: g.label, which: 'previous', stamp, canCompare: true }) }) : null,
          h(PageShot, { page: g.page, which: 'current', stamp, width: 168, caption: compare ? '改后' : '这一页',
            onOpen: () => onZoom({ page: g.page, label: g.label, which: 'current', stamp, canCompare: compare }) })) : null)
    }
    // ── 课件状态：输入框上方一行小标签，详细的在右侧抽屉（卡片铺在输入框上方，收起了也有一长条，影响阅读）──
    // 标签：大纲待确认（带确认按钮）、本轮改了几页、缺几处图和朗读（带“补上”）；没有要说的就一个都不出。
    // 点标签从右侧滑出抽屉：大纲每一页、每页改了什么和改前改后小图、补图结果和下载。盖在页面上，不挤对话。
    const NOTE_RULES = [
      [/图片智能体尚未配置|尚未配置 Qwen Image/, () => '配图没配上：当时服务器没有生图密钥'],
      [/音频智能体尚未配置|尚未配置 Qwen TTS/, () => '朗读没配上：当时服务器没有配音密钥'],
      [/和大纲不一样：大纲里点名要出现的(“[^”]{0,24}”?)/, m => '和大纲不一致：少了' + m[1]],
      [/只有拼音、没有汉字/, () => '朗读没配：只有拼音、没有汉字，配音读不准声调'],
      [/配图未完成[:：]\s*(.{0,24})/, m => '配图没配上：' + m[1]],
      [/朗读音频未完成[:：]\s*(.{0,24})/, m => '朗读没配上：' + m[1]],
    ]
    function plainNote(text) {
      const t = String(text || '')
      for (const [re, out] of NOTE_RULES) {
        const m = t.match(re)
        if (m) return out(m)
      }
      return t.length > 48 ? t.slice(0, 48) + '…' : t
    }
    function plainNotes(list) {
      const notes = Array.from(new Set((list || []).map(plainNote).filter(Boolean)))
      return notes.filter(n => !notes.some(m => m !== n && m.startsWith(n)))   // “配图没配上”被更具体的那条盖住
    }
    function lackText(m) {
      const parts = []
      if (m.image) parts.push('缺图')
      if (m.audio) parts.push('缺朗读')
      return '第 ' + m.page + ' 页' + (m.label ? '（' + m.label + '）' : '') + parts.join('、')
    }
    function lackSummary(missing) {
      const images = missing.reduce((n, m) => n + (m.image || 0), 0)
      const audio = missing.reduce((n, m) => n + (m.audio || 0), 0)
      return '缺 ' + [images ? images + ' 张图' : '', audio ? audio + ' 段朗读' : ''].filter(Boolean).join('、')
    }
    const turnKey = sid => 'beike-ppt-turn:' + sid
    // 标签和抽屉之间的共享状态：标签那边（跟着会话）取数据、做动作，抽屉这边只看、只点
    const pptUi = (() => {
      let state = { open: false, tab: 'changes', data: null }
      const listeners = new Set()
      return {
        get: () => state,
        set(patch) { state = Object.assign({}, state, patch); listeners.forEach(fn => fn()) },
        subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
      }
    })()
    const openPanel = tab => pptUi.set({ open: true, tab })

    function PptBar(props) {
      const { sessionId, inputActions } = props
      if (sessionId) seatSession = sessionId
      const preset = typeof props.useSessions === 'function'
        ? props.useSessions((state) => {
          const one = state && state.byId ? state.byId[sessionId] : undefined
          const value = one && one.projectionValues ? one.projectionValues.agentPreset : undefined
          return typeof value === 'string' ? value : undefined
        })
        : undefined
      const running = typeof props.useSession === 'function' ? props.useSession(s => Boolean(s && s.running)) : false
      // 拿不到会话列表（没有 useSessions）时不按模式挑：宁可在别的模式里多显示，也不能让 PPT 会话里看不见
      const isPpt = preset === PPT_PRESET || typeof props.useSessions !== 'function'
      const [status, setStatus] = React.useState(null)
      const [tick, setTick] = React.useState(0)
      const [since, setSince] = React.useState(() => {
        try { return Number(window.sessionStorage.getItem(turnKey(sessionId))) || 0 } catch (_e) { return 0 }
      })
      const [items, setItems] = React.useState(null)
      const [hidden, setHidden] = React.useState(0)
      const [conf, setConf] = React.useState({ busy: false, error: null })
      const [fillSt, setFillSt] = React.useState({ busy: false, result: null, error: null, at: 0 })
      const [wordsSt, setWordsSt] = React.useState({ busy: false, result: null, error: null, at: 0 })

      React.useEffect(() => {   // 出了新大纲、小工具里改了词表：再问一次服务器
        if (!isPpt) return undefined
        const again = () => setTick(t => t + 1)
        window.addEventListener(OUTLINE_CHANGED, again)
        window.addEventListener(LESSON_CHANGED, again)
        return () => { window.removeEventListener(OUTLINE_CHANGED, again); window.removeEventListener(LESSON_CHANGED, again) }
      }, [isPpt])
      React.useEffect(() => {   // 大纲、缺图缺朗读：打开会话、一轮开始或结束、出了新大纲时问一次；连着来的只问最后一次
        if (!isPpt || fillSt.busy) return undefined
        let alive = true
        const timer = setTimeout(() => {
          fetch(withSession('api/beike.ppt-status', sessionId), { credentials: 'same-origin' }).then(r => r.json()).then((s) => {
            if (!alive) return
            const outline = s && s.ok && s.outline && Array.isArray(s.outline.pages) ? s.outline : null
            const confirmed = Boolean(outline && outline.status === 'confirmed')
            setStatus({ outline, missing: confirmed ? (s.missing_media || []) : [], words: confirmed ? (s.words_changed || []) : [] })
          }).catch(() => {})
        }, 250)
        return () => { alive = false; clearTimeout(timer) }
      }, [isPpt, sessionId, running, tick, fillSt.busy, wordsSt.busy])
      React.useEffect(() => {   // 一轮开始：用服务器的钟记下起点（电脑和服务器的钟可能差几秒）
        if (!isPpt || !running) return undefined
        let alive = true
        fetch(withSession('api/beike.ppt-activity?since=99999999999999', sessionId), { credentials: 'same-origin' }).then(r => r.json()).then((d) => {
          if (!alive || !d || !d.ok) return
          const start = d.now - 3000
          try { window.sessionStorage.setItem(turnKey(sessionId), String(start)) } catch (_e) { /* 记不住就算了 */ }
          setSince(start)
          setItems([])
          setHidden(0)
        }).catch(() => {})
        return () => { alive = false }
      }, [isPpt, running, sessionId])
      React.useEffect(() => {   // 本轮做了什么：做的时候每 3 秒看一次，做完再看一次
        if (!isPpt || !since) return undefined
        let alive = true
        const load = () => fetch(withSession('api/beike.ppt-activity?since=' + since, sessionId), { credentials: 'same-origin' }).then(r => r.json())
          .then((d) => { if (alive && d && d.ok) setItems(d.items || []) }).catch(() => {})
        load()
        const timer = running ? setInterval(load, 3000) : null
        return () => { alive = false; if (timer) clearInterval(timer) }
      }, [isPpt, since, running, sessionId])

      const outline = status && status.outline
      const pending = Boolean(outline && outline.status === 'awaiting_confirmation')
      const missing = (status && status.missing) || []
      const confirm = async () => {
        if (!pending) return
        setConf({ busy: true, error: null })
        try {
          const out = await confirmOutline(outline.outline_id, outline.sha256, sessionId)
          if (!out.ok) { setConf({ busy: false, error: out.error || '确认没成功' }); return }
          setConf({ busy: false, error: null })
          setStatus(Object.assign({}, status, { outline: Object.assign({}, outline, { status: 'confirmed' }) }))
          pptUi.set({ open: false })
          startPages(inputActions)
        } catch (_e) {
          setConf({ busy: false, error: '没连上服务器，请再点一次' })
        }
      }
      const fill = async () => {
        setFillSt({ busy: true, result: null, error: null, at: 0 })
        try {
          const r = await fetch(api('api/beike.ppt-fill'), { method: 'POST', credentials: 'same-origin',
            headers: { 'content-type': 'application/json' }, body: JSON.stringify({ session: sessionId }) })
          const d = await r.json()
          setFillSt(d && d.ok ? { busy: false, result: d, error: null, at: Date.now() } : { busy: false, result: null, error: (d && d.error) || '补图没成功，请再点一次', at: 0 })
        } catch (_e) {
          setFillSt({ busy: false, result: null, error: '没连上服务器，请再点一次', at: 0 })
        }
      }
      const words = (status && status.words) || []
      // 词表改了：只改了拼音、英文的页，按原来的内容重做一遍就换上新的（图和朗读不动），导出过就再导出一版
      const refreshWords = async () => {
        setWordsSt({ busy: true, result: null, error: null, at: 0 })
        try {
          const r = await fetch(api('api/beike.ppt-words'), { method: 'POST', credentials: 'same-origin',
            headers: { 'content-type': 'application/json' }, body: JSON.stringify({ session: sessionId }) })
          const d = await r.json()
          setWordsSt(d && d.ok ? { busy: false, result: d, error: null, at: Date.now() } : { busy: false, result: null, error: (d && d.error) || '没更新成，请再点一次', at: 0 })
        } catch (_e) {
          setWordsSt({ busy: false, result: null, error: '没连上服务器，请再点一次', at: 0 })
        }
      }
      // 汉字改了、词删了的页：程序换不了，把一句话写进输入框交给助理重写
      const askRewrite = (pages) => {
        if (!inputActions || typeof inputActions.setDraft !== 'function') return
        inputActions.setDraft('词表改了：' + pages.map(p => '第 ' + p.page + ' 页用的' + p.words.map(wordChange).join('、')).join('；')
          + '。请按现在的词表重写这几页。')
        pptUi.set({ open: false })
      }
      const turn = since && items !== null && hidden !== since ? groupActivity(items) : null
      React.useEffect(() => {   // 抽屉看的是这里的数据
        pptUi.set({ data: { outline, pending, confirm, conf, turn, running, missing, fill, fillSt, words, refreshWords, wordsSt, askRewrite } })
      })
      React.useEffect(() => () => pptUi.set({ open: false, data: null }), [sessionId])
      if (!isPpt) return null

      const chips = []
      if (pending) {
        chips.push(h('div', { key: 'outline', className: 'bkr-chip bkr-chip-main' },
          h('span', null, '大纲等你确认 · 第 ' + outline.version + ' 版 ' + outline.pages.length + ' 页'
            + (outline.kept && outline.kept.length ? '（沿用 ' + outline.kept.length + ' 页）' : '')),
          h('button', { type: 'button', className: 'bkr-chip-link', onClick: () => openPanel('outline') }, '看大纲'),
          h('button', { type: 'button', className: 'bkr-confirm bkr-chip-btn', disabled: conf.busy, onClick: confirm },
            conf.busy ? '确认中……' : '确认大纲并开始做'),
          conf.error ? h('span', { className: 'bkr-err' }, conf.error) : null))
      }
      if (turn) {
        const fails = turn.pages.reduce((n, g) => n + g.fails.length, 0)
        const made = turn.pages.filter(g => g.last).length
        const exported = turn.others.filter(it => it.kind === 'export' && it.ok).pop()
        const parts = []
        if (made) parts.push((running ? '已做 ' : '改了 ') + made + ' 页')
        if (fails) parts.push('挡回 ' + fails + ' 次')
        if (exported) parts.push('导出第 ' + exported.version + ' 版')
        if (parts.length) {
          chips.push(h('button', { key: 'turn', type: 'button', className: 'bkr-chip' + (fails ? ' bkr-chip-warn' : ''), onClick: () => openPanel('changes') },
            (running ? '正在做：' : '本轮：') + parts.join(' · ') + ' ›'))
        } else if (!running && !turn.others.length) {
          chips.push(h('span', { key: 'turn', className: 'bkr-chip bkr-chip-quiet' }, '本轮没有改动课件',
            h('button', { type: 'button', className: 'bkr-chip-x', title: '不看了', onClick: () => setHidden(since) }, '×')))
        }
      }
      if (fillSt.busy) {
        chips.push(h('span', { key: 'media', className: 'bkr-chip' }, '正在补图和朗读……'))
      } else if (fillSt.result) {
        const r = fillSt.result
        chips.push(h('div', { key: 'media', className: 'bkr-chip' },
          h('button', { type: 'button', className: 'bkr-chip-link', onClick: () => openPanel('media') },
            (r.filled && r.filled.length ? '补好了 ' + r.filled.length + ' 页' : '这次没补上') + (r.export ? ' · 第 ' + r.export.version + ' 版' : '') + ' ›'),
          r.export ? h(HeaderDownload, { absolutePath: r.export.abs_path }) : null,
          h('button', { type: 'button', className: 'bkr-chip-x', title: '不看了', onClick: () => setFillSt({ busy: false, result: null, error: null, at: 0 }) }, '×')))
      } else if (missing.length || fillSt.error) {
        chips.push(h('div', { key: 'media', className: 'bkr-chip' },
          missing.length ? h('button', { type: 'button', className: 'bkr-chip-link', onClick: () => openPanel('media') }, lackSummary(missing) + ' ›') : null,
          h('button', { type: 'button', className: 'bkr-confirm bkr-chip-btn', onClick: fill }, '补上'),
          fillSt.error ? h('span', { className: 'bkr-err' }, fillSt.error) : null))
      }
      if (wordsSt.busy) {
        chips.push(h('span', { key: 'words', className: 'bkr-chip' }, '正在按新词表更新……'))
      } else if (wordsSt.result) {
        const r = wordsSt.result
        chips.push(h('div', { key: 'words', className: 'bkr-chip' + (r.rewrite && r.rewrite.length ? ' bkr-chip-warn' : '') },
          h('button', { type: 'button', className: 'bkr-chip-link', onClick: () => openPanel('words') },
            (r.updated && r.updated.length ? '按新词表更新了 ' + r.updated.length + ' 页' : '没有能直接换的页')
            + (r.export ? ' · 第 ' + r.export.version + ' 版' : '') + (r.rewrite && r.rewrite.length ? ' · ' + r.rewrite.length + ' 页要重写' : '') + ' ›'),
          r.export ? h(HeaderDownload, { absolutePath: r.export.abs_path }) : null,
          h('button', { type: 'button', className: 'bkr-chip-x', title: '不看了', onClick: () => setWordsSt({ busy: false, result: null, error: null, at: 0 }) }, '×')))
      } else if (words.length) {
        const easy = words.filter(w => !w.redo).length
        chips.push(h('div', { key: 'words', className: 'bkr-chip bkr-chip-warn', 'data-beike-ppt-words': '' },
          h('button', { type: 'button', className: 'bkr-chip-link', onClick: () => openPanel('words') },
            '词表改过：第 ' + words.map(w => w.page).join('、') + ' 页用的是旧词 ›'),
          easy ? h('button', { type: 'button', className: 'bkr-confirm bkr-chip-btn', onClick: refreshWords }, '按新词表更新') : null,
          wordsSt.error ? h('span', { className: 'bkr-err' }, wordsSt.error) : null))
      }
      if (!chips.length) return null
      return h('div', { className: 'bkr-pptbar', 'data-beike-ppt-bar': '' }, chips)
    }
    /** 「苹果」英文改了 / 「苹果」汉字改了（现在是「青苹果」）/ 「苹果」删了 */
    function wordChange(w) {
      return '「' + w.hanzi + '」' + w.what + (w.now ? '（现在是「' + w.now + '」）' : '')
    }

    function PptPanel() {
      const s = React.useSyncExternalStore(pptUi.subscribe, pptUi.get, pptUi.get)
      const [zoom, setZoom] = React.useState(null)
      React.useEffect(() => {
        if (!s.open) return undefined
        const onKey = (e) => { if (e.key === 'Escape' && !zoom) pptUi.set({ open: false }) }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
      }, [s.open, zoom])
      if (!s.open || !s.data) return null
      const d = s.data
      const tab = s.tab
      let body
      if (tab === 'outline') {
        body = d.outline
          ? h(React.Fragment, null,
            outlineHead(d.outline),
            d.pending ? h('div', { className: 'bkr-dock-tip' }, keptTip(d.outline)) : h('div', { className: 'bkr-ok' }, '✓ 这份大纲已确认'),
            outlinePages(d.outline.pages),
            d.pending ? h('div', { className: 'bkr-outline-foot' }, confirmBar(d.conf, d.confirm)) : null)
          : h('div', { className: 'bkr-muted' }, '还没有大纲。')
      } else if (tab === 'changes') {
        const t = d.turn
        body = !t || (!t.pages.length && !t.others.length)
          ? h('div', { className: 'bkr-muted' }, d.running ? '正在做，还没有动到课件。' : '这一轮没有改动课件。')
          : h(React.Fragment, null,
            t.others.map((it, i) => { const line = otherLine(it); return line ? h('div', { key: 'o' + i, className: 'bkr-muted' }, line) : null }),
            h('ul', { className: 'bkr-change-pages' }, t.pages.map(g => h(PageChange, { key: g.page, g, onZoom: setZoom }))))
      } else if (tab === 'words') {
        const r = d.wordsSt.result
        const left = r ? (r.rewrite || []) : d.words.filter(w => w.redo)
        const easy = r ? [] : d.words.filter(w => !w.redo)
        body = h(React.Fragment, null,
          h('div', { className: 'bkr-muted' }, '这节课的词表改过以后，下面这几页用的还是改之前的词。'),
          r && (r.updated || []).length ? h(React.Fragment, null,
            h('div', { className: 'bkr-ok' }, '✓ 按新词表更新了：' + r.updated.map(x => '第 ' + x.page + ' 页').join('、') + '（拼音、英文换成新的，别的没动）'),
            r.export ? h('div', { className: 'bkr-media-export' }, '已导出 ' + r.export.name, h(HeaderDownload, { absolutePath: r.export.abs_path })) : null,
            h('div', { className: 'bkr-change-shots bkr-wrap' }, r.updated.slice(0, 12).map(x => h(PageShot, {
              key: x.page, page: x.page, which: 'current', stamp: d.wordsSt.at, width: 190, caption: '第 ' + x.page + ' 页',
              onOpen: () => setZoom({ page: x.page, label: x.label, which: 'current', stamp: d.wordsSt.at, canCompare: true }),
            })))) : null,
          easy.length ? h(React.Fragment, null,
            h('ul', { className: 'bkr-change-list' }, easy.map(w => h('li', { key: w.page },
              '第 ' + w.page + ' 页' + (w.label ? ' · ' + w.label : '') + '：' + w.words.map(wordChange).join('、')))),
            h('div', { className: 'bkr-muted' }, '只改了拼音、英文：按原来的内容重做这几页，换上新的拼音、英文，别的文字、图和朗读都不动；导出过就再导出一版。'),
            h('button', { type: 'button', className: 'bkr-confirm', disabled: d.wordsSt.busy, onClick: d.refreshWords },
              d.wordsSt.busy ? '正在更新……' : '按新词表更新这几页')) : null,
          left.length ? h(React.Fragment, null,
            h('ul', { className: 'bkr-change-fails' }, left.map(w => h('li', { key: w.page },
              '第 ' + w.page + ' 页' + (w.label ? ' · ' + w.label : '') + '：' + w.words.map(wordChange).join('、') + '——汉字改了或词删了，程序换不了，要重写这一页'))),
            h('button', { type: 'button', className: 'bkr-btn', onClick: () => d.askRewrite(left) }, '交给助理重写这几页')) : null,
          !easy.length && !left.length && !(r && (r.updated || []).length) ? h('div', { className: 'bkr-muted' }, '做好的页用的都是现在的词表。') : null,
          d.wordsSt.error ? h('div', { className: 'bkr-err' }, d.wordsSt.error) : null)
      } else {
        const f = d.fillSt
        const r = f.result
        body = h(React.Fragment, null,
          f.busy ? h('div', null, '正在补图和朗读……一张图、一段朗读各两三秒，补完会自动导出新一版。') : null,
          r ? h(React.Fragment, null,
            h('div', null, r.filled && r.filled.length ? '补好了 ' + r.filled.length + ' 页：' + r.filled.map(x => '第 ' + x.page + ' 页').join('、') : '这次没有补上任何一页。'),
            (r.still_missing || []).length ? h('ul', { className: 'bkr-change-fails' }, r.still_missing.map(m => h('li', { key: m.page },
              '第 ' + m.page + ' 页还是没补上' + (m.warnings && m.warnings.length ? '：' + plainNote(m.warnings[0]) : '')))) : null,
            r.export ? h('div', { className: 'bkr-media-export' }, '已导出 ' + r.export.name, h(HeaderDownload, { absolutePath: r.export.abs_path })) : null,
            (r.filled || []).length ? h('div', { className: 'bkr-change-shots bkr-wrap' }, r.filled.slice(0, 12).map(x => h(PageShot, {
              key: x.page, page: x.page, which: 'current', stamp: f.at, width: 190, caption: '第 ' + x.page + ' 页',
              onOpen: () => setZoom({ page: x.page, label: x.label, which: 'current', stamp: f.at, canCompare: false }),
            }))) : null) : null,
          !f.busy && !r ? (d.missing.length
            ? h(React.Fragment, null,
              h('div', null, '这几页还缺：'),
              h('ul', { className: 'bkr-change-list' }, d.missing.map(m => h('li', { key: m.page }, lackText(m)))),
              h('div', { className: 'bkr-muted' }, '补的时候文字一个字不动，已经有的图也不动；补完自动导出新的一版。'),
              h('button', { type: 'button', className: 'bkr-confirm', onClick: d.fill }, '补上缺的图和朗读'))
            : h('div', { className: 'bkr-muted' }, '做好的页都有配图和朗读了。')) : null,
          f.error ? h('div', { className: 'bkr-err' }, f.error) : null)
      }
      const tabs = [['outline', '大纲'], ['changes', '本轮改动'], ['media', '配图和朗读']]
        .concat(d.words.length || d.wordsSt.result || tab === 'words' ? [['words', '词表改动']] : [])
      return h('div', { className: 'bkr-panel bkr-ppt-panel', role: 'dialog', 'aria-label': '课件', 'data-beike-ppt-panel': tab },
        h('div', { className: 'bkr-head' },
          h('div', { className: 'bkr-title' }, h('b', null, '课件')),
          h('button', { type: 'button', className: 'bkr-close', 'aria-label': '关闭', onClick: () => pptUi.set({ open: false }) }, '×')),
        h('div', { className: 'bkr-tabs' }, tabs.map(([key, label]) => h('button', {
          key, type: 'button', className: tab === key ? 'on' : '', onClick: () => pptUi.set({ tab: key }) }, label))),
        h('div', { className: 'bkr-ppt-body' }, body),
        zoom ? h(ZoomView, { zoom, onClose: () => setZoom(null) }) : null)
    }

    // ── 简单任务的打印素材（词卡 PDF）：输入框上方一行小标签，点开右侧抽屉 ──────────────────
    // 智能体说“拼音我逐张核对过”，靠的是自己看图、自己说，不可靠。这里给学生看的是打印工具自己记下的结果
    // （print_cards.py status）：程序从 PDF 里读回来的核对单、每页小图（从 PDF 画的，所见即所印）、
    // 和上一版比改了什么、哪张插图没画成、哪几处拼音要核对。标签只在简单任务的会话里、这一轮做过词卡时出现。
    const SIMPLE_PRESET = 'beike-simple'
    const printTurnKey = sid => 'beike-print-turn:' + sid
    const printUi = (() => {
      let state = { open: false, jobId: null, jobs: [] }
      const listeners = new Set()
      return {
        get: () => state,
        set(patch) { state = Object.assign({}, state, patch); listeners.forEach(fn => fn()) },
        subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
      }
    })()

    function PrintPageShot({ job, page, width, onOpen }) {
      const [src, setSrc] = React.useState(null)
      const [failed, setFailed] = React.useState(false)
      React.useEffect(() => {
        let alive = true
        setSrc(null)
        setFailed(false)
        fetch(withSession('api/beike.print-page?job=' + job + '&page=' + page), { credentials: 'same-origin' }).then(r => r.json())
          .then((d) => { if (alive) { if (d && d.ok && d.image) setSrc(d.image); else setFailed(true) } })
          .catch(() => { if (alive) setFailed(true) })
        return () => { alive = false }
      }, [job, page])
      const box = { width: width + 'px', height: Math.round(width * 297 / 210) + 'px' }
      return h('button', { type: 'button', className: 'bkr-shot', onClick: onOpen, title: '看大图' },
        src ? h('img', { src, alt: '第 ' + page + ' 页', className: 'bkr-print-img', style: box })
          : h('span', { className: 'bkr-shot-empty', style: box }, failed ? '小图不在了' : '……'),
        h('span', { className: 'bkr-shot-cap' }, '第 ' + page + ' 页'))
    }

    function PrintZoom({ job, page, pages, onClose, onPage }) {
      React.useEffect(() => {
        const onKey = (e) => { if (e.key === 'Escape') onClose() }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
      }, [onClose])
      const width = Math.min(620, (window.innerWidth || 800) - 80, Math.round(((window.innerHeight || 900) - 140) * 210 / 297))
      return h('div', { className: 'bkr-zoom', onClick: onClose },
        h('div', { className: 'bkr-zoom-box', onClick: e => e.stopPropagation() },
          h('div', { className: 'bkr-zoom-bar' },
            h('b', null, '第 ' + page + ' / ' + pages + ' 页'),
            page > 1 ? h('button', { type: 'button', onClick: () => onPage(page - 1) }, '上一页') : null,
            page < pages ? h('button', { type: 'button', onClick: () => onPage(page + 1) }, '下一页') : null,
            h('button', { type: 'button', className: 'bkr-zoom-close', onClick: onClose }, '关闭')),
          h(PrintPageShot, { job, page, width, onOpen: () => {} })))
    }

    function printChip(job) {
      if (!job.ok) return '词卡没做成 ›'
      const lack = (job.missing_pictures || []).length
      const check = (job.to_check || []).length
      const kind = job.card_version && job.card_version !== '讲解' ? '（' + job.card_version + '）' : ''
      return '词卡' + kind + '第 ' + job.version + ' 版 · ' + (job.cards || []).length + ' 张 · 核对通过'
        + (lack ? ' · 缺 ' + lack + ' 张插图' : '') + (check ? ' · ' + check + ' 处请核对' : '') + ' ›'
    }

    function PrintBar(props) {
      const { sessionId } = props
      if (sessionId) seatSession = sessionId
      const preset = typeof props.useSessions === 'function'
        ? props.useSessions((state) => {
          const one = state && state.byId ? state.byId[sessionId] : undefined
          const value = one && one.projectionValues ? one.projectionValues.agentPreset : undefined
          return typeof value === 'string' ? value : undefined
        })
        : undefined
      const running = typeof props.useSession === 'function' ? props.useSession(s => Boolean(s && s.running)) : false
      const isSimple = preset === SIMPLE_PRESET || typeof props.useSessions !== 'function'
      const [since, setSince] = React.useState(() => {
        try { return Number(window.sessionStorage.getItem(printTurnKey(sessionId))) || 0 } catch (_e) { return 0 }
      })
      const [jobs, setJobs] = React.useState([])
      const [hidden, setHidden] = React.useState(0)
      React.useEffect(() => {   // 一轮开始：用服务器的钟记下起点（电脑和服务器的钟可能差几秒）
        if (!isSimple || !running) return undefined
        let alive = true
        fetch(withSession('api/beike.print-status?since=99999999999999', sessionId), { credentials: 'same-origin' }).then(r => r.json()).then((d) => {
          if (!alive || !d || !d.ok) return
          const start = d.now - 3000
          try { window.sessionStorage.setItem(printTurnKey(sessionId), String(start)) } catch (_e) { /* 记不住就算了 */ }
          setSince(start)
          setJobs([])
          setHidden(0)
        }).catch(() => {})
        return () => { alive = false }
      }, [isSimple, running, sessionId])
      React.useEffect(() => {   // 这一轮做了哪几版：做的时候每 3 秒看一次，做完再看一次
        if (!isSimple || !since) return undefined
        let alive = true
        const load = () => fetch(withSession('api/beike.print-status?since=' + since, sessionId), { credentials: 'same-origin' }).then(r => r.json())
          .then((d) => { if (alive && d && d.ok) setJobs(d.jobs || []) }).catch(() => {})
        load()
        const timer = running ? setInterval(load, 3000) : null
        return () => { alive = false; if (timer) clearInterval(timer) }
      }, [isSimple, since, running, sessionId])
      React.useEffect(() => { printUi.set({ jobs }) }, [jobs])
      React.useEffect(() => () => printUi.set({ open: false, jobs: [] }), [sessionId])
      if (!isSimple || !jobs.length || hidden === since) return null
      const last = jobs[jobs.length - 1]
      const warn = !last.ok || (last.missing_pictures || []).length
      return h('div', { className: 'bkr-pptbar', 'data-beike-print-bar': '' },
        h('div', { className: 'bkr-chip' + (warn ? ' bkr-chip-warn' : '') },
          h('button', { type: 'button', className: 'bkr-chip-link', onClick: () => printUi.set({ open: true, jobId: last.id }) }, printChip(last)),
          last.ok ? h(HeaderDownload, { absolutePath: last.pdf_abs }) : null,
          h('button', { type: 'button', className: 'bkr-chip-x', title: '不看了', onClick: () => setHidden(since) }, '×')))
    }

    function PrintPanel() {
      const s = React.useSyncExternalStore(printUi.subscribe, printUi.get, printUi.get)
      const [zoom, setZoom] = React.useState(null)
      React.useEffect(() => {
        if (!s.open) return undefined
        const onKey = (e) => { if (e.key === 'Escape' && !zoom) printUi.set({ open: false }) }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
      }, [s.open, zoom])
      if (!s.open || !s.jobs.length) return null
      const job = s.jobs.find(j => j.id === s.jobId) || s.jobs[s.jobs.length - 1]
      const list = (title, items, cls) => (items || []).length
        ? h(React.Fragment, null, h('div', { className: 'bkr-print-sub' }, title),
          h('ul', { className: cls }, items.map((line, i) => h('li', { key: i }, line))))
        : null
      const body = !job.ok
        ? h('div', { className: 'bkr-err' }, job.error || '这次没做成。')
        : h(React.Fragment, null,
          h('div', { className: 'bkr-print-head' },
            h('b', null, job.title), h('span', { className: 'bkr-muted' }, '第 ' + job.version + ' 版 · '
              + (job.card_version ? job.card_version + '版 · ' : '') + job.layout + ' · ' + job.pages + ' 页'),
            h(HeaderDownload, { absolutePath: job.pdf_abs })),
          h('div', { className: 'bkr-ok' }, '✓ ' + job.check),
          list(job.version > 1 ? '和上一版比' : '', job.version > 1 ? job.changes : [], 'bkr-change-list'),
          list('插图没画成（位置留了虚线框）', job.missing_pictures, 'bkr-change-fails'),
          list('请核对', job.to_check, 'bkr-change-list bkr-print-check'),
          h('table', { className: 'bkr-print-table' },
            h('thead', null, h('tr', null, ['', '汉字', '拼音', '拼音出处', '英文', '插图'].map(t => h('th', { key: t }, t)))),
            h('tbody', null, (job.cards || []).map(c => h('tr', { key: c.no },
              h('td', null, c.no), h('td', { className: 'bkr-print-hz' }, c.hanzi), h('td', null, c.pinyin), h('td', { className: 'bkr-muted' }, c.pinyin_source),
              h('td', null, c.english), h('td', { className: c.picture_status === 'failed' ? 'bkr-err' : 'bkr-muted' },
                { none: '不配图', new: '新画的', reused: '沿用', failed: '没画成' }[c.picture_status] || ''))))),
          h('div', { className: 'bkr-change-shots bkr-wrap' }, Array.from({ length: Math.min(job.pages || 0, 12) }, (_v, i) => h(PrintPageShot, {
            key: job.id + '-' + (i + 1), job: job.id, page: i + 1, width: 140, onOpen: () => setZoom(i + 1) }))))
      return h('div', { className: 'bkr-panel bkr-ppt-panel', role: 'dialog', 'aria-label': '打印素材', 'data-beike-print-panel': '' },
        h('div', { className: 'bkr-head' },
          h('div', { className: 'bkr-title' }, h('b', null, '打印素材')),
          h('button', { type: 'button', className: 'bkr-close', 'aria-label': '关闭', onClick: () => printUi.set({ open: false }) }, '×')),
        s.jobs.length > 1 ? h('div', { className: 'bkr-tabs' }, s.jobs.map(j => h('button', {
          key: j.id, type: 'button', className: j.id === job.id ? 'on' : '', onClick: () => printUi.set({ jobId: j.id }) },
        j.ok ? '第 ' + j.version + ' 版' : '没做成'))) : null,
        h('div', { className: 'bkr-ppt-body' }, body),
        zoom ? h(PrintZoom, { job: job.id, page: zoom, pages: job.pages, onClose: () => setZoom(null), onPage: setZoom }) : null)
    }

    // ── 回答正文里的书名：标出来、点了打开 ─────────────────────────
    const supported = typeof CSS !== 'undefined' && CSS.highlights && typeof Highlight === 'function'
    const resolved = new Map()   // 书名 → { book_id, title } 或 null（不是书库的书、拿不准）
    const asking = new Set()
    let cites = []

    function segmentsOf(root) {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
        acceptNode(node) {
          const parent = node.parentElement
          if (!parent || parent.closest(SKIP)) return NodeFilter.FILTER_REJECT
          return node.nodeValue ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP
        },
      })
      const segs = []
      let text = ''
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        segs.push({ node: n, start: text.length })
        text += n.nodeValue
      }
      return { segs, text }
    }
    function pointAt(segs, offset) {
      let lo = 0
      let hi = segs.length - 1
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1
        if (segs[mid].start <= offset) lo = mid
        else hi = mid - 1
      }
      const seg = segs[lo]
      return [seg.node, Math.max(0, Math.min(offset - seg.start, seg.node.nodeValue.length))]
    }
    /** 在一段文字里找书名（和可能跟着的页码）：[{ index, length, title, page }] */
    function findCitations(text) {
      const out = []
      CITE.lastIndex = 0
      for (let m = CITE.exec(text); m; m = CITE.exec(text)) {
        out.push({ index: m.index, length: m[0].length, title: m[1].trim(), page: Number(m[2] || m[3] || m[4] || m[5]) || null })
      }
      return out
    }

    async function askTitles(titles) {
      titles.forEach(t => asking.add(t))
      try {
        const res = await fetch(api('api/beike.resolve'), {
          method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ titles }),
        })
        const data = await res.json()
        titles.forEach(t => resolved.set(t, data && data.ok && data.books ? data.books[t] || null : null))
      } catch (_error) {
        titles.forEach(t => resolved.set(t, null))
      } finally {
        titles.forEach(t => asking.delete(t))
        scan()
      }
    }

    function scan() {
      if (!supported) return
      const found = []
      const ask = []
      document.querySelectorAll(SCOPE).forEach((root) => {
        const { segs, text } = segmentsOf(root)
        if (!segs.length) return
        findCitations(text).forEach((c) => {
          if (!resolved.has(c.title)) {
            if (!asking.has(c.title) && ask.indexOf(c.title) < 0) ask.push(c.title)
            return
          }
          const book = resolved.get(c.title)
          if (!book) return
          const range = document.createRange()
          try {
            const a = pointAt(segs, c.index)
            const b = pointAt(segs, c.index + c.length)
            range.setStart(a[0], a[1])
            range.setEnd(b[0], b[1])
          } catch (_error) {
            return
          }
          found.push({ range, book: book.book_id, page: c.page })
        })
      })
      const same = found.length === cites.length && found.every((c, i) => {
        const o = cites[i].range
        return c.book === cites[i].book && c.page === cites[i].page && c.range.startContainer === o.startContainer
          && c.range.startOffset === o.startOffset && c.range.endContainer === o.endContainer && c.range.endOffset === o.endOffset
      })
      if (!same) {   // 标记没变就不碰页面
        cites = found
        CSS.highlights.set(HL, new Highlight(...found.map(c => c.range)))
      }
      if (ask.length) askTitles(ask.slice(0, 50))
    }
    function citeAt(x, y) {
      for (const c of cites) {
        const rects = c.range.getClientRects()
        for (let i = 0; i < rects.length; i++) {
          const r = rects[i]
          if (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return c
        }
      }
      return null
    }

    function startHighlighter() {
      if (!supported) return () => {}
      // 页面上任何变化（包括在输入框里打字）都重扫、重画标记的话，会打断输入法拼字、打出乱码。
      // 所以：输入框里的变化一概不理，只看回答；输入法拼字时一律等拼完再扫。
      let timer = null
      let composing = false
      const schedule = () => {
        if (timer === null) {
          timer = setTimeout(() => {
            timer = null
            if (composing) schedule()   // 正在拼字：等拼完
            else scan()
          }, SCAN_MS)
        }
      }
      const touchesAnswers = (records) => records.some((r) => {
        const el = r.target.nodeType === 1 ? r.target : r.target.parentElement
        if (!el || el.closest('[contenteditable], textarea, input')) return false
        if (el.closest(SCOPE)) return true
        const nodes = Array.from(r.addedNodes).concat(Array.from(r.removedNodes))
        return nodes.some(n => n.nodeType === 1 && (n.matches(SCOPE) || n.querySelector(SCOPE) !== null))
      })
      const observer = new MutationObserver((records) => { if (touchesAnswers(records)) schedule() })
      observer.observe(document.body, { subtree: true, childList: true, characterData: true })
      const onCompositionStart = () => { composing = true }
      const onCompositionEnd = () => { composing = false }
      document.addEventListener('compositionstart', onCompositionStart, true)
      document.addEventListener('compositionend', onCompositionEnd, true)
      const onClick = (e) => {
        if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
        const selection = window.getSelection()
        if (selection && !selection.isCollapsed) return   // 在选字，不打断
        if (!(e.target instanceof Element) || !e.target.closest(SCOPE)) return
        const c = citeAt(e.clientX, e.clientY)
        if (!c) return
        e.preventDefault()
        e.stopPropagation()
        openBook({ book: c.book, page: c.page })
      }
      let frame = 0
      const onMove = (e) => {
        if (frame) return
        frame = requestAnimationFrame(() => {
          frame = 0
          const inside = e.target instanceof Element && e.target.closest(SCOPE)
          document.documentElement.toggleAttribute('data-bkr-cite-hover', Boolean(inside && citeAt(e.clientX, e.clientY)))
        })
      }
      document.addEventListener('click', onClick, true)
      document.addEventListener('mousemove', onMove, { passive: true })
      schedule()
      return () => {
        observer.disconnect()
        if (timer !== null) clearTimeout(timer)
        document.removeEventListener('click', onClick, true)
        document.removeEventListener('mousemove', onMove)
        document.removeEventListener('compositionstart', onCompositionStart, true)
        document.removeEventListener('compositionend', onCompositionEnd, true)
        document.documentElement.removeAttribute('data-bkr-cite-hover')
        CSS.highlights.delete(HL)
      }
    }

    const CSS_TEXT = `
.bkr-panel {
  position: fixed; top: 64px; right: 16px; bottom: 16px; z-index: 900;
  width: min(460px, calc(100vw - 32px)); display: flex; flex-direction: column;
  background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary);
  border: 1px solid var(--dsw-alias-border-l2); border-radius: 14px;
  box-shadow: 0 12px 40px rgba(0, 0, 0, .18); overflow: hidden;
  font-size: 14px; line-height: 1.75;
}
.bkr-head { display: flex; align-items: flex-start; gap: 8px; padding: 14px 14px 8px 18px; border-bottom: 1px solid var(--dsw-alias-border-l3); }
.bkr-title { flex: 1; min-width: 0; }
.bkr-book { font-weight: 600; font-size: 15px; line-height: 1.5; }
.bkr-meta { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 4px; font-size: 12px; color: var(--dsw-alias-label-secondary); }
.bkr-label { display: inline-block; padding: 0 6px; border-radius: 6px; font-size: 12px; line-height: 20px;
  color: var(--dsw-alias-state-business-primary); background: color-mix(in srgb, var(--dsw-alias-state-business-primary) 10%, transparent); }
.bkr-close { flex: none; width: 28px; height: 28px; border: 0; border-radius: 8px; background: transparent; cursor: pointer;
  font-size: 20px; line-height: 28px; color: var(--dsw-alias-label-secondary); }
.bkr-close:hover { background: var(--dsw-alias-interactive-bg-hover); }
.bkr-note { padding: 6px 18px; font-size: 12px; line-height: 1.6; color: var(--dsw-alias-label-caption); border-bottom: 1px solid var(--dsw-alias-border-l3); }
.bkr-body { flex: 1; overflow: auto; padding: 12px 18px 18px; }
.bkr-empty, .bkr-hint { color: var(--dsw-alias-label-secondary); font-size: 13px; padding: 8px 0; }
.bkr-passage { padding: 10px 12px; margin: 0 -12px 6px; border-radius: 10px; border-left: 3px solid transparent; }
.bkr-passage[data-target] { background: color-mix(in srgb, var(--dsw-alias-state-business-primary) 8%, transparent);
  border-left-color: var(--dsw-alias-state-business-primary); }
.bkr-where { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; color: var(--dsw-alias-label-tertiary); margin-bottom: 4px; }
.bkr-quote { white-space: pre-wrap; word-break: break-word; }
.bkr-table { font-size: 12px; overflow-x: auto; white-space: pre; }
.bkr-foot { display: flex; gap: 8px; justify-content: space-between; padding: 10px 14px; border-top: 1px solid var(--dsw-alias-border-l3); }
.bkr-foot button, .bkr-toc-go { border: 1px solid var(--dsw-alias-border-l2); background: transparent; border-radius: 8px;
  padding: 4px 10px; font: inherit; font-size: 13px; color: var(--dsw-alias-label-primary); cursor: pointer; }
.bkr-foot button:hover:not(:disabled), .bkr-toc-go:hover { background: var(--dsw-alias-interactive-bg-hover); }
.bkr-foot button:disabled { opacity: .4; cursor: default; }
.bkr-toc { list-style: none; margin: 0; padding: 0; }
.bkr-toc li { margin: 0 0 8px; }
.bkr-toc-go { display: flex; gap: 10px; justify-content: space-between; width: 100%; text-align: left; border-color: transparent; padding: 4px 8px; }
.bkr-toc-go small { flex: none; color: var(--dsw-alias-label-tertiary); }
.bkr-sum { font-size: 12px; line-height: 1.6; color: var(--dsw-alias-label-caption); padding: 0 8px; }
.bkr-dl { display: inline-flex; align-items: center; gap: 4px; height: 28px; padding: 0 8px; border-radius: 8px;
  font-size: 13px; color: var(--dsw-alias-label-secondary); text-decoration: none; white-space: nowrap;
  position: relative; z-index: 1; }
.bkr-dl:hover { background: var(--dsw-alias-interactive-bg-hover); color: var(--dsw-alias-label-primary); }
.bkr-dl-big { height: 36px; padding: 0 14px; border: 1px solid var(--dsw-alias-border-l2); color: var(--dsw-alias-label-primary); }
.bkr-outline { border: 1px solid var(--dsw-alias-border-l2); border-radius: 12px; padding: 12px 14px; margin: 6px 0;
  font-size: 13.5px; line-height: 1.6; color: var(--dsw-alias-label-primary); }
.bkr-outline-head { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 8px; }
.bkr-outline-head b { font-size: 14.5px; }
.bkr-outline-pages { list-style: none; margin: 0; padding: 0; max-height: 360px; overflow: auto; }
.bkr-outline-pages li { display: grid; grid-template-columns: 28px 76px minmax(0, 1fr); gap: 8px; padding: 5px 0;
  border-top: 1px solid var(--dsw-alias-border-l3); }
.bkr-outline-no { color: var(--dsw-alias-label-tertiary); text-align: right; }
.bkr-outline-type { color: var(--dsw-alias-state-business-primary); }
.bkr-outline-title small { display: block; color: var(--dsw-alias-label-caption); font-size: 12px; }
.bkr-outline-title em { font-style: normal; color: var(--dsw-alias-label-tertiary); font-size: 12px; }
.bkr-dock { margin: 0 0 8px; border-color: var(--dsw-alias-state-business-primary); background: var(--dsw-alias-bg-base);
  box-shadow: 0 2px 12px rgba(0, 0, 0, .06); }
.bkr-dock .bkr-outline-pages { max-height: 30vh; }
.bkr-dock-tip { font-weight: 600; margin-bottom: 6px; color: var(--dsw-alias-state-business-primary); }
.bkr-outline-title em.bkr-kept { color: var(--dsw-alias-state-success-primary); }
.bkr-changes .bkr-change-pages { list-style: none; margin: 0; padding: 0; max-height: 36vh; overflow: auto; }
.bkr-change { padding: 8px 0; border-top: 1px solid var(--dsw-alias-border-l3); }
.bkr-change-head { display: flex; flex-wrap: wrap; gap: 8px; align-items: baseline; }
.bkr-change-list, .bkr-change-fails { margin: 4px 0 0; padding-left: 18px; font-size: 13px; }
.bkr-change-fails li { color: var(--dsw-alias-state-error-primary); }
.bkr-change-where { color: var(--dsw-alias-label-secondary); }
.bkr-change del { color: var(--dsw-alias-label-tertiary); }
.bkr-change ins { text-decoration: none; background: color-mix(in srgb, var(--dsw-alias-state-success-primary) 14%, transparent); padding: 0 2px; border-radius: 3px; }
.bkr-change-shots { display: flex; gap: 10px; margin-top: 6px; }
.bkr-shot { display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 0; border: 0; background: none; cursor: zoom-in; font: inherit; }
.bkr-shot-cap { font-size: 12px; color: var(--dsw-alias-label-secondary); }
.bkr-shot-empty { display: flex; align-items: center; justify-content: center; font-size: 12px; color: var(--dsw-alias-label-tertiary);
  border: 1px dashed var(--dsw-alias-border-l2); border-radius: 6px; }
.bkr-slide { position: relative; overflow: hidden; border: 1px solid var(--dsw-alias-border-l2); border-radius: 6px; flex: none; }
.bkr-slide-text { overflow: hidden; line-height: 1.2; word-break: break-word; display: flex; flex-direction: column; justify-content: center; }
.bkr-slide-text p { margin: 0; }
.bkr-slide-audio { display: flex; align-items: center; justify-content: center; font-size: 26px; border-radius: 50%; background: #0000000f; }
.bkr-slide-noimg { display: flex; align-items: center; justify-content: center; color: #999; border: 2px dashed #ccc; }
.bkr-slide-table { border-collapse: collapse; table-layout: fixed; }
.bkr-slide-table td { border: 1px solid; padding: 4px 6px; overflow: hidden; }
.bkr-zoom { position: fixed; inset: 0; z-index: 2147483000; background: rgba(0, 0, 0, .55); display: flex; align-items: center; justify-content: center; }
.bkr-zoom-box { background: var(--dsw-alias-bg-base); border-radius: 12px; padding: 12px; box-shadow: 0 10px 40px rgba(0, 0, 0, .3); }
.bkr-zoom-bar { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.bkr-zoom-bar button { border: 1px solid var(--dsw-alias-border-l2); background: transparent; border-radius: 8px; padding: 2px 12px; font: inherit; cursor: pointer; }
.bkr-zoom-bar button.on { background: var(--dsw-alias-state-business-primary); color: #fff; border-color: transparent; }
.bkr-zoom-close { margin-left: auto; }
.bkr-pptbar { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 6px; }
.bkr-chip { display: inline-flex; align-items: center; gap: 8px; min-height: 30px; padding: 2px 12px; border-radius: 16px;
  border: 1px solid var(--dsw-alias-border-l2); background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary);
  font: inherit; font-size: 13px; line-height: 1.4; max-width: 100%; box-shadow: 0 1px 4px rgba(0, 0, 0, .05); }
button.bkr-chip { cursor: pointer; }
.bkr-chip-main { border-color: var(--dsw-alias-state-business-primary); }
.bkr-chip-warn { border-color: var(--dsw-alias-state-error-primary); }
.bkr-chip-quiet { color: var(--dsw-alias-label-tertiary); box-shadow: none; }
.bkr-chip-link { border: 0; background: none; padding: 0; font: inherit; color: var(--dsw-alias-state-business-primary); cursor: pointer; }
.bkr-chip-btn { padding: 3px 12px; font-size: 12.5px; border-radius: 12px; }
.bkr-chip-x { border: 0; background: none; padding: 0 2px; font-size: 16px; line-height: 1; color: var(--dsw-alias-label-tertiary); cursor: pointer; }
.bkr-chip .bkr-dl { height: 24px; padding: 0 8px; }
.bkr-ppt-panel .bkr-tabs { display: flex; gap: 4px; padding: 8px 14px 0; border-bottom: 1px solid var(--dsw-alias-border-l3); }
.bkr-ppt-panel .bkr-tabs button { border: 0; background: none; padding: 6px 10px; font: inherit; font-size: 13.5px; cursor: pointer;
  color: var(--dsw-alias-label-secondary); border-bottom: 2px solid transparent; }
.bkr-ppt-panel .bkr-tabs button.on { color: var(--dsw-alias-state-business-primary); border-bottom-color: var(--dsw-alias-state-business-primary); }
.bkr-ppt-body { flex: 1; overflow: auto; padding: 10px 16px 16px; display: flex; flex-direction: column; gap: 8px; }
.bkr-ppt-body .bkr-outline-pages, .bkr-ppt-body .bkr-change-pages { max-height: none; }
.bkr-ppt-body .bkr-change-pages { list-style: none; margin: 0; padding: 0; }
.bkr-change-shots.bkr-wrap { flex-wrap: wrap; }
.bkr-media-body { display: flex; flex-direction: column; gap: 6px; font-size: 13.5px; }
.bkr-media-export { display: flex; align-items: center; gap: 10px; }
.bkr-dock-toggle { margin-left: auto; border: 1px solid var(--dsw-alias-border-l2); background: transparent; border-radius: 8px;
  padding: 2px 10px; font: inherit; font-size: 12.5px; color: var(--dsw-alias-label-secondary); cursor: pointer; }
.bkr-outline-foot { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 10px; }
.bkr-confirm { border: 0; border-radius: 8px; padding: 6px 14px; font: inherit; font-weight: 600; cursor: pointer;
  color: #fff; background: var(--dsw-alias-state-business-primary); }
.bkr-confirm:disabled { opacity: .6; cursor: default; }
.bkr-btn { border: 1px solid var(--dsw-alias-border-l2); border-radius: 8px; padding: 5px 12px; font: inherit; font-size: 13px; cursor: pointer;
  background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary); }
.bkr-btn:hover { border-color: var(--dsw-alias-state-business-primary); }
.bkr-muted { color: var(--dsw-alias-label-secondary); font-size: 12.5px; }
.bkr-ok { color: var(--dsw-alias-state-success-primary); font-weight: 600; }
.bkr-err { color: var(--dsw-alias-state-error-primary); font-size: 12.5px; }
.bkr-print-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.bkr-print-sub { font-weight: 600; font-size: 13px; margin-top: 2px; }
.bkr-print-check li { color: var(--dsw-alias-state-warning-primary, #a15c00); }
.bkr-print-table { border-collapse: collapse; width: 100%; font-size: 13px; }
.bkr-print-table th, .bkr-print-table td { padding: 4px 6px; border-bottom: 1px solid var(--dsw-alias-border-l3); text-align: left; vertical-align: top; }
.bkr-print-table th { font-weight: 600; color: var(--dsw-alias-label-secondary); white-space: nowrap; }
.bkr-print-hz { font-size: 16px; }
.bkr-print-img { display: block; object-fit: contain; background: #fff; border: 1px solid var(--dsw-alias-border-l2); border-radius: 4px; }
::highlight(beike-cite) { color: var(--dsw-alias-state-business-primary); text-decoration: underline dotted; text-underline-offset: 3px; }
html[data-bkr-cite-hover] ${SCOPE} { cursor: pointer; }
`

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.effect(() => {
          const el = document.createElement('style')
          el.setAttribute('data-beike-reader', '')
          el.textContent = CSS_TEXT
          document.head.appendChild(el)
          return () => { el.remove() }
        }, 'beike-reader: styles')
        ctx.effect(() => {
          const onOpen = e => { openBook(e.detail) }
          window.addEventListener(EVENT, onOpen)
          return () => window.removeEventListener(EVENT, onOpen)
        }, 'beike-reader: open-book event')
        ctx.effect(() => startHighlighter(), 'beike-reader: citations in answers')
        ctx.slots.inject('shell.overlay', () => ctx.slots.register({ name: 'shell.overlay', id: 'beike-reader' }, ReaderPanel))
        ctx.slots.inject('tool.call.toolview', () => ctx.slots.register({ name: 'tool.call.toolview', key: OUTLINE_TOOL }, OutlineCard))
        // 课件状态：输入框上方一行小标签，详细的在右侧抽屉
        ctx.slots.inject('conversation.input.dock', () => ctx.slots.register({
          name: 'conversation.input.dock', id: 'beike-ppt-bar', order: 5,
        }, PptBar))
        ctx.slots.inject('shell.overlay', () => ctx.slots.register({ name: 'shell.overlay', id: 'beike-ppt-panel' }, PptPanel))
        // 简单任务的打印素材（词卡 PDF）：同样是一行小标签＋右侧抽屉
        ctx.slots.inject('conversation.input.dock', () => ctx.slots.register({
          name: 'conversation.input.dock', id: 'beike-print-bar', order: 6,
        }, PrintBar))
        ctx.slots.inject('shell.overlay', () => ctx.slots.register({ name: 'shell.overlay', id: 'beike-print-panel' }, PrintPanel))
        ctx.slots.inject('deliverables.file.actions', () => ctx.slots.register({
          name: 'deliverables.file.actions', id: 'beike-download',
        }, CardDownload))
        ctx.slots.inject('sidebar.right.tab.document.actions', () => ctx.slots.register({
          name: 'sidebar.right.tab.document.actions', id: 'beike-download',
        }, HeaderDownload))
        ctx.slots.inject('sidebar.right.tab.document.unpreviewable', () => ctx.slots.register({
          name: 'sidebar.right.tab.document.unpreviewable', id: 'beike-download',
        }, EmptyDownload))
        if (window.__BEIKE_READER_TEST__) Object.assign(window.__BEIKE_READER_TEST__, { findCitations, OutlineCard, PptBar, PptPanel, pptUi, PrintBar, PrintPanel, printUi, plainNote, SlidePreview, safeHtml })   // 只在测试里挂
      },
    }
  },
})
