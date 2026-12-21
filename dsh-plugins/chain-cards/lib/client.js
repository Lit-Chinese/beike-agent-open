/*
 * 备课思维链卡片 · 浏览器这一半。
 *
 * 教案智能体每走一步，备课工具（beike_chain）在返回文字末尾附一段
 * <beike-card>{…}</beike-card>。这里认出它，画在一根“思路线”上：左边一根细线串起各步，
 * 每步一个圆点，圆点颜色表示标签；这一步的一句话像打字一样出来。点开看理由、做法对照
 * （本班情况 ✓ ✗ ?）、选择、风险、红线和原话出处。
 *
 * 教案模式的对话分三层：
 *   主　默认看得见：思维链每步一行、智能体说给学生的话、提问卡、交付的文件。
 *       停下来检查、做法选择、改判、你决定是主干（点大、字深）；事实、查资料是次要（点小、字浅）。
 *   次　点开一行才看见：这一步的理由、事实清单、做法对照、原话和页码。
 *   技术　对话里不显示（模型照样产生，“轨迹”页里都有）：思考草稿、翻书读教材查等级、
 *       读写文件、运行命令、联网搜索。模型在想的时候，思考草稿的位置换成一行“正在想”。
 * 技术层靠样式表按模式隐藏：会话头上放一个看不见的记号，只有教案模式的会话受影响。
 * PPT、游戏模式照 dsh 原样显示；它们的查书工具走 beike_lookup，画成一行小字。
 *
 * 另外把左上角和首页的名字换成靓中文的标志和“备课智能体”，
 * 网页标题换成“靓中文 · 备课智能体”，dsh 自带的“预览版说明”弹窗自动点掉。标志图由登录门给（/__gate/…）；本机没有门就显示文字。
 * 只用 dsh 的主题变量（--dsw-alias-*），不引 dsh 的界面包，不改 dsh 源码。
 */
window.__ModuleLoader__.load({
  id: '@beike/dsh-client-ui-chain-cards',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const CHAIN = 'mcp__beike_chain__'      // 教案模式的备课工具
    const LOOKUP = 'mcp__beike_lookup__'    // PPT、游戏模式的查书工具
    const VOICE = 'mcp__beike_voice__'      // 朗读插件（四个模式都挂）
    const PDF = 'mcp__beike_pdf__'          // 看 PDF 插件（四个模式都挂）
    const LESSON_PRESET = 'beike-lesson'
    const CARD_OPEN = '<beike-card>'
    const CARD_CLOSE = '</beike-card>'
    const BRAND_TEAM = '靓中文'
    const BRAND_TITLE = '靓中文 · 备课智能体'
    const ICON_URL = '/__gate/icon.png'
    const LOGO_URL = '/__gate/logo.webp'
    const DSH_WELCOME = ['预览版说明', 'Preview notice']
    const BRAND_PRODUCT = '备课智能体'
    const TYPE_MS = 32          // 打字速度：每个字的间隔
    const FRESH_MS = 4000       // 这么久以内出来的结果算“刚想出来”，要打字、要淡入；翻历史不动

    const TAGS = { fact: '事实', check: '停下来检查', lookup: '查资料', choose: '做法选择', revise: '改判', you: '你决定' }
    const TAG_OF_KIND = {
      note: 'fact', wonder: 'check', flag: 'check', ask: 'check', lookup: 'lookup',
      weigh: 'choose', settle: 'choose', rule_out: 'choose', revise: 'revise',
    }
    // 次一级的步骤：点小、字浅，让停下来检查、做法选择、改判、你决定显出来
    const MINOR_TAGS = { fact: true, lookup: true }

    // 进思维链的动作。running 是还没想完时，“正在想”后面那句话
    const STEPS = {
      chain_note: { tag: 'fact', running: '在整理这一课的事实' },
      chain_wonder: { tag: 'check', running: '停下来想一想' },
      chain_flag: { tag: 'check', running: '在想这里的代价' },
      chain_ask: { tag: 'check', running: '在想要问你什么' },
      chain_lookup: { tag: 'lookup', running: '在记下查到的东西' },
      chain_weigh: { tag: 'choose', running: '在比较几种做法' },
      chain_settle: { tag: 'choose', running: '在定这一步' },
      chain_rule_out: { tag: 'choose', running: '在排除一条路' },
      chain_revise: { tag: 'revise', running: '在改刚才的判断' },
    }

    // 教案模式里，翻书这些技术动作做的时候显示成“正在想 · 在翻书”，做完就收起来
    const DOING = {
      kb_search: () => '在翻书',
      kb_get: () => '在翻原文',
      kb_lesson: () => '在读教材原文',
      kb_level: a => '在查等级标准' + (a.term ? '：' + a.term : ''),
      chain_open: () => '在翻看备课要点',
      chain_render: () => '在整理这一轮的思路',
      lesson_word: () => '在排版 Word',
      kb_books: () => '在看书架',
      kb_toc: a => '在翻目录' + (a.book ? '：' + a.book : ''),
      kb_read: a => '在读原文' + (a.book ? '：' + a.book : ''),
    }

    const CN_LEVEL = ['', '一级', '二级', '三级', '四级', '五级', '六级', '七—九级', '七—九级', '七—九级']

    // 不进思维链的工具：一行小字。title(args, result) 返回 [标题, 补充]
    const QUIET = {
      chain_open: (a, r) => ['翻看备课要点', r && r.node_name],
      chain_render: () => ['整理这一轮的备课思路'],
      lesson_word: (a, r) => ['排版 Word', r && r.name],
      kb_books: () => ['看书架'],
      kb_toc: a => ['翻目录：' + (a.book || ''), a.lesson_no ? '第' + a.lesson_no + '课' : null],
      kb_read: a => ['读原文：' + (a.book || ''), a.page ? '书 ' + a.page + ' 页' : null],
      kb_search: (a, r, card) => ['翻书：' + (a.query || ''),
        card ? (card.count ? '找到 ' + card.count + ' 条' : '没找到') : null],
      kb_get: (a, r) => ['翻到原文', r && r.passage ? where(r.passage) : (r && r.found === false ? '没找到' : null)],
      kb_lesson: (a, r) => ['读教材原文', r ? (r.found === false ? '没找到这一课' : pageSpan(r.blocks)) : null],
      kb_level: (a, r) => ['查等级标准：' + (a.term || ''), r && Array.isArray(r.matches)
        ? (r.matches.length ? r.matches.map(m => CN_LEVEL[Number(m.level)] || m.level).filter(uniq).join('、') : '等级表里没有')
        : null],
      chain_state: () => ['查看当前方案'],
      chain_profile_update: () => ['更新学情'],
      chain_decide: a => ['定下做法', a.label],
      chain_backtrack: () => ['退回上一步'],
      chain_propose: a => ['提出新做法（待复核）', a.label],
      chain_confirm_proposal: () => ['复核新做法'],
      chain_answer: () => ['记下你的回答'],
      chain_veto: () => ['记下你的否决'],
      lesson_plan_get: () => ['读取教案'],
      lesson_plan_save: () => ['保存教案新版本'],
      ppt_get: () => ['读取课件'],
      ppt_outline_save: () => ['保存课件大纲'],
      ppt_deck_save: () => ['生成课件'],
      artifact_start: () => ['提交成果任务'],
      artifact_build: () => ['生成成果'],
      artifact_cancel: () => ['取消成果任务'],
      // PPT 工作区的课件工具（大纲卡片由“书页预览与下载”插件画，带“确认大纲”按钮）
      ppt_catalog: () => ['看课件页型目录'],
      ppt_page: (a, r) => ['做第 ' + (a.page || '?') + ' 页' + (r && r.label ? '：' + r.label : ''),
        r ? [r.images && r.images !== '0/0' ? '配图 ' + r.images : null,
          r.audio && r.audio !== '0/0' ? '朗读 ' + r.audio : null,
          r.warnings && r.warnings.length ? r.warnings.length + ' 条提醒' : null, r.progress].filter(Boolean).join(' · ') : null],
      ppt_export: (a, r) => ['导出 PPTX', r ? '第 ' + r.version + ' 版 · ' + r.pages + ' 页'
        + (r.status === 'partial' ? '（未完成稿，计划 ' + r.planned + ' 页）' : '') : null],
      ppt_status: (a, r) => ['看课件进度', r && Array.isArray(r.done) ? '已做 ' + r.done.length + ' 页' : null],
      // 简单任务的小工具
      media_image: (a, r) => ['生成图片：' + (a.description || '').slice(0, 20), r && r.name ? '存为 素材/' + r.name : null],
      media_voice: (a, r) => ['生成朗读：' + (a.text || (Array.isArray(a.sentences) ? a.sentences.map(x => (x && x.text) || x || '').join('') : '')).slice(0, 20),
        r && r.name ? '存为 素材/' + r.name : null],
      // 看 PDF：“看 PDF：第30课.pdf · 第 1—6 页（共 10 页）· 6 页看图”
      pdf_view: (a, r) => ['看 PDF：' + ((r && r.file) || String(a.file || '').split('/').pop()).slice(0, 24),
        r && Array.isArray(r.pages) && r.pages.length ? [
          '第 ' + r.pages[0].page + (r.pages.length > 1 ? '—' + r.pages[r.pages.length - 1].page : '') + ' 页（共 ' + r.total_pages + ' 页）',
          r.pages.filter(p => p.as === '图片').length ? r.pages.filter(p => p.as === '图片').length + ' 页看图' : null,
          r.pages.filter(p => p.as === '文字').length ? r.pages.filter(p => p.as === '文字').length + ' 页读字' : null,
        ].filter(Boolean).join(' · ') : null],
      pinyin: (a, r) => ['标拼音', r && Array.isArray(r.polyphones) && r.polyphones.length ? r.polyphones.length + ' 个多音字要核对' : null],
      lesson_get: (a, r) => ['看这节课的词表和成品', r && Array.isArray(r.words) ? r.words.length + ' 个词'
        + (r.materials && r.materials.length ? ' · ' + r.materials.length + ' 份成品' : '') : null],
      lesson_edit: (a, r) => ['改这节课的词表', r && Array.isArray(r.done) ? r.done.join('；') : null],
      exercise_make: (a, r) => [(a.base_id ? '接着改练习' : '做练习') + (a.type ? '：' + a.type : '')
        + (a.type === '排序' && a.order_mode ? '（' + a.order_mode + '）' : ''),
        r && r.version ? '第 ' + r.version + ' 版 · 核对通过' : null],
      material_refresh: (a, r) => ['按新词表重做一版', r && r.version ? '第 ' + r.version + ' 版 · 核对通过' : null],
      radical_cards_make: (a, r) => [(a.base_id ? '接着改部首卡' : '做部首卡'),
        r && r.version ? '第 ' + r.version + ' 版 · ' + (Array.isArray(r.cards) ? r.cards.length + ' 张 · ' : '') + '核对通过' : null],
      uno_make: (a, r) => [(a.base_id ? '接着改中文 UNO' : '做中文 UNO') + (a.face ? '：' + a.face : ''),
        r && r.version ? '第 ' + r.version + ' 版 · ' + (r.cards ? r.cards + ' 张 · ' : '') + '核对通过' : null],
      game_cards_make: (a, r) => [(a.base_id ? '接着改' : '做') + (a.kind || '游戏卡片')
        + (Array.isArray(a.cards) ? '：' + a.cards.length + ' 种' + (a.copies > 1 ? ' × ' + a.copies + ' 份' : '') : ''),
        r && r.version ? '第 ' + r.version + ' 版 · ' + (r.total ? r.total + ' 张 · ' : '') + '核对通过' : null],
      copybook_make: (a, r) => [(a.base_id ? '接着改字帖' : '做字帖') + (a.grid ? '：' + a.grid : ''),
        r && r.version ? '第 ' + r.version + ' 版 · ' + (Array.isArray(r.chars) ? r.chars.length + ' 个字 · ' : '') + '核对通过' : null],
      print_cards: (a, r) => [(a.base_id ? '接着改词卡' : '做词卡 PDF') + (a.version ? '（' + a.version + '）' : '')
        + (Array.isArray(a.cards) ? '：' + a.cards.length + ' 张' : Array.isArray(a.word_ids) ? '：' + a.word_ids.length + ' 个词' : '')
        + (a.layout ? ' · ' + a.layout : ''),
        r && r.name ? '第 ' + r.version + ' 版 · 核对通过' + (r.missing_pictures && r.missing_pictures.length ? ' · 缺 ' + r.missing_pictures.length + ' 张插图' : '') : null],
    }

    function uniq(v, i, all) { return all.indexOf(v) === i }
    // 这一次读到的是书上哪几页（整课分页读，每次只回几段）
    function pageSpan(blocks) {
      const pages = (blocks || []).map(b => b.book_page).filter(n => typeof n === 'number')
      if (!pages.length) return null
      const lo = Math.min.apply(null, pages)
      const hi = Math.max.apply(null, pages)
      return '书 ' + (lo === hi ? lo : lo + '–' + hi) + ' 页'
    }
    function pad(n) { return n < 10 ? '0' + n : String(n) }
    function hhmm(ms) {
      if (!ms) return ''
      const d = new Date(ms)
      return pad(d.getHours()) + ':' + pad(d.getMinutes())
    }
    function parseJson(raw) {
      if (typeof raw !== 'string' || raw === '') return null
      try { const v = JSON.parse(raw); return v && typeof v === 'object' ? v : null } catch (e) { return null }
    }
    function resultText(block) {
      return (block.content || []).filter(b => b && b.type === 'text').map(b => b.text).join('\n')
    }
    function cardOf(text) {
      const i = text.lastIndexOf(CARD_OPEN)
      if (i < 0) return null
      const j = text.indexOf(CARD_CLOSE, i)
      return j < 0 ? null : parseJson(text.slice(i + CARD_OPEN.length, j))
    }
    function firstLine(text) {
      const s = String(text || '').trim()
      const n = s.indexOf('\n')
      return n < 0 ? s : s.slice(0, n)
    }
    function where(s) {
      const book = s.book ? '《' + s.book + '》' : ''
      const page = s.page !== undefined && s.page !== null ? '第 ' + s.page + ' 页' : '未记页码'
      return (s.author ? s.author + ' ' : '') + book + ' · ' + page
    }

    // ── 小零件 ──────────────────────────────────────────────
    function Dots() {
      return h('span', { className: 'bkc-dots', 'aria-hidden': true }, h('i'), h('i'), h('i'))
    }
    function Mark({ state }) {
      const m = state === 'met' ? '✓' : state === 'unmet' ? '✗' : '?'
      const label = state === 'met' ? '符合' : state === 'unmet' ? '不符合' : '不知道'
      return h('b', { className: 'bkc-mark', 'data-state': state || 'unknown', title: label }, m)
    }
    // 点出处看书上那一页：交给“书页预览与下载”插件（beike-reader）的阅读面板。
    // 书库的段按编号打开；地图引文等编号对不上的，按书名和页码打开。
    function openBook(s) {
      window.dispatchEvent(new CustomEvent('beike:open-book', {
        detail: { hit: /^[0-9a-f]{10}$/.test(s.hit_id || '') ? s.hit_id : undefined, book: s.book, page: s.page },
      }))
    }
    // 原话出处做成书签：书 | 原话 / 《书名》· 第几页；有书名的点了能看原文
    function Sources({ list, head }) {
      if (!list || !list.length) return null
      return h('div', { className: 'bkc-src' },
        head ? h('div', { className: 'bkc-cap' }, head) : null,
        list.map((s, i) => {
          const can = Boolean(s.hit_id || s.book)
          const go = (e) => { e.stopPropagation(); openBook(s) }
          return h('div', {
            key: i, className: 'bkc-bookmark',
            role: can ? 'button' : undefined, tabIndex: can ? 0 : undefined,
            title: can ? '看书上这一页' : undefined,
            onClick: can ? go : undefined,
            onKeyDown: can ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(e) } } : undefined,
          },
          h('span', { className: 'bkc-bm', 'aria-hidden': true }, '书'),
          h('div', null,
            s.quote ? h('div', { className: 'bkc-quote' }, '“' + s.quote + '”') : null,
            s.did ? h('div', { className: 'bkc-did' }, '书里的做法：' + s.did) : null,
            h('div', { className: 'bkc-where' }, where(s) + (s.state ? ' · ' + s.state : ''),
              can ? h('span', { className: 'bkc-open' }, '看原文 ›') : null)))
        }))
    }

    // 做法对照：几种做法并排成小卡片，选中的那张描边；下面是选择、好处、风险、红线
    function WeighDetail({ card }) {
      const options = card.options || []
      const chosen = options.find(o => o.chosen) || {}
      const lines = []
      if (card.chose) {
        lines.push(h('dt', { key: 'a', 'data-k': 'choice' }, '选择'),
          h('dd', { key: 'b' }, card.chose + (card.because && card.because.length ? '。考虑到' + card.because.join('、') + '。' : '')))
      }
      if (chosen.why) lines.push(h('dt', { key: 'c' }, '好处'), h('dd', { key: 'd' }, chosen.why))
      if (chosen.risk) lines.push(h('dt', { key: 'e', 'data-k': 'risk' }, '风险'), h('dd', { key: 'f' }, chosen.risk))
      if (chosen.redline) lines.push(h('dt', { key: 'g', 'data-k': 'red' }, '红线'), h('dd', { key: 'h' }, chosen.redline))
      return h(React.Fragment, null,
        h('div', { className: 'bkc-cap' }, options.length + ' 条路'
          + (options.some(o => (o.conditions || []).length) ? ' · 条件旁是本班情况' : '')
          + (options.some(o => o.mine) ? ' · 标“自己想的”是书里没有、这节课想到的' : '')),
        h('div', { className: 'bkc-opts' }, options.map((o, i) => h('div', {
          key: i, className: 'bkc-opt', 'data-chosen': o.chosen ? '' : undefined,
        },
          h('div', { className: 'bkc-opt-name' }, h('span', null, o.label), o.chosen ? h('em', null, '选这条') : null,
            o.mine ? h('small', { className: 'bkc-mine' }, '自己想的') : null),
          // 每条路的好处和代价都摆出来：没选的那几条，代价就是不选它的原因
          o.why ? h('div', { className: 'bkc-opt-why' }, o.why) : null,
          !o.chosen && o.risk ? h('div', { className: 'bkc-opt-risk' }, '不选：' + o.risk) : null,
          (o.conditions || []).map((c, k) => h('div', { key: k, className: 'bkc-cond' },
            h(Mark, { state: c.state }),
            h('span', null, c.text, c.fact ? h('small', null, c.fact) : null)))))),
        lines.length ? h('dl', { className: 'bkc-kv' }, lines) : null,
        h(Sources, { list: card.sources }))
    }

    function SearchDetail({ card }) {
      const hits = card.hits || []
      if (!hits.length) return h('div', { className: 'bkc-cap' }, '这次没翻到。没翻到也是有效结果，不会编出处。')
      return h(Sources, { list: hits, head: '翻到 ' + card.count + ' 条，这里列前 ' + hits.length + ' 条' })
    }

    // 点开后的第二层：理由（事实列成条）、做法对照、原话
    function StepDetail({ card }) {
      if (card.kind === 'weigh' && (card.options || []).length > 0) return h(WeighDetail, { card })
      const items = card.kind === 'note' ? (card.items || []) : []
      return h(React.Fragment, null,
        items.length
          ? h('ul', { className: 'bkc-items' }, items.map((x, i) => h('li', { key: i }, x)))
          : card.body ? h('div', { className: 'bkc-reason' }, card.body) : null,
        card.leads_to
          ? h('dl', { className: 'bkc-kv' }, h('dt', { 'data-k': 'choice' }, /[？?]\s*$/.test(card.leads_to) ? '接下来要定' : '所以'),
            h('dd', null, card.leads_to))
          : null,
        card.not_chosen
          ? h('dl', { className: 'bkc-kv' }, h('dt', { 'data-k': 'risk' }, '没选'), h('dd', null, card.not_chosen + (card.why_not ? '：' + card.why_not : '')))
          : null,
        h(Sources, { list: card.sources }))
    }

    // ── 思路线上的一步 ─────────────────────────────────────────
    // 一句话像打字一样出来；翻历史、刷新页面时直接整句显示
    function useTyped(text, animate) {
      const [n, setN] = React.useState(animate ? 0 : text.length)
      React.useEffect(() => {
        if (!animate) {
          setN(text.length)
          return undefined
        }
        let k = 0
        setN(0)
        const id = setInterval(() => {
          k += 1
          setN(k)
          if (k >= text.length) clearInterval(id)
        }, TYPE_MS)
        return () => clearInterval(id)
      }, [text, animate])
      return [text.slice(0, n), n < text.length]
    }

    function StepShell({ tag, minor, depth, fresh, thinking, open, expandable, onToggle, label, end, detail, children }) {
      const onKey = e => {
        if (!expandable || (e.key !== 'Enter' && e.key !== ' ')) return
        e.preventDefault()
        onToggle()
      }
      return h('div', {
        className: 'bkc-root bkc-step' + (fresh ? ' bkc-fresh' : '') + (thinking ? ' bkc-thinking' : ''),
        'data-tag': tag,
        'data-weight': minor ? 'minor' : 'major',
        'data-depth': depth ? String(depth) : undefined,
        'data-open': open ? '' : undefined,
      },
        h('div', {
          className: 'bkc-srow',
          'data-expandable': expandable ? '' : undefined,
          role: expandable ? 'button' : undefined,
          tabIndex: expandable ? 0 : undefined,
          'aria-expanded': expandable ? open : undefined,
          onClick: expandable ? onToggle : undefined,
          onKeyDown: expandable ? onKey : undefined,
        },
          h('span', { className: 'bkc-dot', 'aria-hidden': true }),
          h('span', { className: 'bkc-tag' }, label),
          h('span', { className: 'bkc-main' }, ...React.Children.toArray(children)),
          h('span', { className: 'bkc-end' }, ...React.Children.toArray(end))),
        open && detail ? h('div', { className: 'bkc-detail' }, detail) : null)
    }

    function StepView(props) {
      const { phase, block, raw, args, text, card, open, toggle, time } = props
      const spec = STEPS[raw]
      // 看着它想出来的一步（挂上时还在进行中），结果到了就打字；直接挂上的旧结果不动
      const live = React.useRef(phase !== 'result').current
      const settled = phase === 'result' && !block.isError
      const c = settled ? (card || fallbackCard(raw, args)) : null
      const fresh = settled && (live || Date.now() - (block.time || 0) < FRESH_MS)
      const [typed, typing] = useTyped(c ? c.title || '' : '', fresh)

      if (phase !== 'result') {
        return h(StepShell, { tag: spec.tag, thinking: true, label: '正在想' },
          h('span', { className: 'bkc-title' }, spec.running), h(Dots))
      }
      if (block.isError) {
        // 没记上的一步（多半是参数不合格、退回让模型重写），不算思维链，归技术层
        return h(Row, { time },
          h('span', { className: 'bkc-main' }, h('span', { className: 'bkc-err' }, '这一步没记上：' + firstLine(text))),
          h('span'))
      }
      const tag = c.by === 'student' ? 'you' : (TAG_OF_KIND[c.kind] || spec.tag)
      const expandable = (c.kind === 'weigh' && (c.options || []).length > 0)
        || (c.sources || []).length > 0 || (c.items || []).length > 0 || Boolean(c.body)
      const showSection = c.section && (c.new_section === undefined || c.new_section)
      return h(StepShell, {
        tag, minor: MINOR_TAGS[tag], depth: c.depth, fresh, open, expandable, onToggle: toggle,
        label: TAGS[tag],
        detail: expandable ? h(StepDetail, { card: c }) : null,
        end: [
          showSection ? h('span', { className: 'bkc-sec' }, c.section) : null,
          h('span', { className: 'bkc-time' }, time),
        ],
      },
        h('span', { className: typing ? 'bkc-title bkc-typing' : 'bkc-title' }, typed),
        expandable && !typing ? h('span', { className: 'bkc-more', 'aria-hidden': true }, '›') : null)
    }

    // 没带卡片的旧结果（或运行时工具）：从参数拼一句
    function fallbackCard(raw, a) {
      const kind = raw.replace('chain_', '')
      if (raw === 'chain_ask') {
        const items = a.items || []
        return { kind: 'ask', title: '我停下来问你几件事', body: items.map((x, i) => (i + 1) + '. ' + x).join('　') }
      }
      return { kind, title: a.topic || a.chose || '', body: a.finding || (a.items || []).join('；'), section: a.section }
    }

    // ── 翻书等一行小字（PPT、游戏模式里照常显示）──────────────────
    function Row({ time, open, expandable, onToggle, children, detail }) {
      const onKey = e => {
        if (!expandable || (e.key !== 'Enter' && e.key !== ' ')) return
        e.preventDefault()
        onToggle()
      }
      return h('div', { className: 'bkc-root' },
        h('div', {
          className: 'bkc-row',
          'data-expandable': expandable ? '' : undefined,
          role: expandable ? 'button' : undefined,
          tabIndex: expandable ? 0 : undefined,
          'aria-expanded': expandable ? open : undefined,
          onClick: expandable ? onToggle : undefined,
          onKeyDown: expandable ? onKey : undefined,
        }, h('span', { className: 'bkc-qtime' }, time), ...React.Children.toArray(children)),
        open && detail ? h('div', { className: 'bkc-qdetail' }, detail) : null)
    }

    function QuietView(props) {
      const { phase, block, raw, args, text, card, open, toggle, time, chain } = props
      const running = phase !== 'result'
      if (chain && running) {
        return h(StepShell, { tag: 'lookup', minor: true, thinking: true, label: '正在想' },
          h('span', { className: 'bkc-title' }, DOING[raw] ? DOING[raw](args) : '在想'), h(Dots))
      }
      const result = phase === 'result' && !block.isError ? parseJson(text.trim().startsWith('{') ? text : '') : null
      const parts = QUIET[raw](args, result, card)
      const isSearch = raw === 'kb_search' && card
      const renderText = raw === 'chain_render' && phase === 'result' && !block.isError ? text : ''
      const err = phase === 'result' && block.isError
      // 做 PPT 时一页页“Error: …放不下 / 'pos' / 坐标”的红字刷屏，老师会以为坏了。
      // 退回重做是检查在把关，不是坏了：这一行只写“没通过检查，退回重做”，原因点开再看（去掉 Error: 前缀）
      const why = err ? firstLine(text).replace(/^Error:\s*/i, '') : ''
      const expandable = !running && (isSearch || renderText !== '' || err)
      const detail = isSearch ? h(SearchDetail, { card })
        : renderText ? h('div', { className: 'bkc-pre' }, renderText)
          : err ? h('div', { className: 'bkc-pre' }, why) : null
      return h(Row, { time, open, expandable, onToggle: toggle, detail },
        h('span', { className: 'bkc-main' },
          h('span', { className: running ? 'bkc-quiet-title bkc-running' : 'bkc-quiet-title' }, parts[0] + (running ? '…' : '')),
          err ? h('span', { className: 'bkc-redo' }, ' · 没通过检查，退回重做 ›')
            : parts[1] ? h('span', { className: 'bkc-quiet-more' }, ' · ' + parts[1]) : null),
        h('span'))
    }

    function ChainToolView(props) {
      const { phase, block, toolName, useDisclosure } = props
      const { expanded, toggle } = useDisclosure()
      const chain = toolName.startsWith(CHAIN)
      const raw = toolName.slice((chain ? CHAIN : toolName.startsWith(VOICE) ? VOICE : toolName.startsWith(PDF) ? PDF : LOOKUP).length)
      const argsRaw = phase === 'result' ? (block.call ? block.call.argsRaw : '') : phase === 'start' ? block.argsRaw : ''
      const args = React.useMemo(() => parseJson(argsRaw) || {}, [argsRaw])
      const text = React.useMemo(() => phase === 'result' ? resultText(block) : '', [phase, block])
      const card = React.useMemo(() => phase === 'result' && !block.isError ? cardOf(text) : null, [phase, block, text])
      const time = hhmm(phase === 'result' ? (block.callTime || block.time) : block.time)
      const shared = { phase, block, raw, args, text, card, open: expanded, toggle, time, chain }
      return chain && STEPS[raw] ? h(StepView, shared) : h(QuietView, shared)
    }

    // 会话头上的记号：告诉样式表这是教案模式的会话。看不见，也不占位置
    function ModeMark({ sessionId, useSessions }) {
      const preset = useSessions(state => {
        const row = state.byId[sessionId]
        const value = row && row.projectionValues ? row.projectionValues.agentPreset : undefined
        return typeof value === 'string' ? value : undefined
      })
      return preset === undefined ? null : h('span', { 'data-bkc-mode': preset, hidden: true })
    }

    // ── 名字：靓中文 · 备课智能体 ────────────────────────────
    // 图取不到（本机没有登录门）就退回一个“靓”字方块
    function BrandMark({ size }) {
      const edge = size || 24
      const [broken, setBroken] = React.useState(false)
      if (!broken) {
        return h('img', { className: 'bkc-logo bkc-logo-img', src: ICON_URL, alt: '', 'aria-hidden': true,
          width: edge, height: edge, style: { width: edge, height: edge }, onError: () => setBroken(true) })
      }
      return h('span', {
        className: 'bkc-logo', 'aria-hidden': true,
        style: { width: edge, height: edge, fontSize: Math.round(edge * 0.56) },
      }, '靓')
    }
    function BrandName() {
      return h('span', { className: 'bkc-brand', title: BRAND_TEAM + ' · ' + BRAND_PRODUCT },
        h('b', null, BRAND_TEAM), h('i', { 'aria-hidden': true }), h('span', null, BRAND_PRODUCT))
    }
    // 登录门（服务器上的 deploy/m1-web/gate.mjs）在的时候，侧栏底下放“退出登录”；本机没有门就不显示
    function LogoutButton({ wide }) {
      const [user, setUser] = React.useState('')
      React.useEffect(() => {
        let alive = true
        fetch('/__gate/me', { credentials: 'same-origin', cache: 'no-store' })
          .then(res => (res.ok ? res.json() : null))
          .then(data => { if (alive && data && data.user) setUser(String(data.user)) })
          .catch(() => {})
        return () => { alive = false }
      }, [])
      if (!user) return null
      return h('a', { className: 'bkc-logout', href: '/logout', title: '退出登录（' + user + '）', 'data-bkc-logout': '' },
        wide ? '退出登录' : '退出')
    }

    // 首页标题：标志加名字；dsh 原来那行“探索未至之境 · 预览版”用样式藏掉
    function HeroBrand({ size }) {
      const [broken, setBroken] = React.useState(false)
      if (!broken) {
        return h('span', { className: 'bkc-hero', 'data-bkc-hero': '' },
          h('img', { className: 'bkc-hero-logo', src: LOGO_URL, alt: '靓中文 Lit Chinese', onError: () => setBroken(true) }),
          h('i', { className: 'bkc-hero-bar', 'aria-hidden': true }),
          h('span', { className: 'bkc-hero-product' }, BRAND_PRODUCT))
      }
      return h('span', { className: 'bkc-hero', 'data-bkc-hero': '' },
        h(BrandMark, { size: size || 34 }), h(BrandName))
    }

    // 网页标题：dsh 会按语言把它设成“DSH 本地构建”之类，这里一直改回我们的名字
    function keepTitle() {
      const fix = () => { if (document.title !== BRAND_TITLE) document.title = BRAND_TITLE }
      fix()
      const head = document.querySelector('head')
      const watch = new MutationObserver(fix)
      if (head) watch.observe(head, { subtree: true, childList: true, characterData: true })
      return () => watch.disconnect()
    }
    // dsh 第一次打开会弹“预览版说明”（DeepSeek Harness 的介绍）；不是给老师看的，出来就替老师点“继续”
    function skipDshWelcome() {
      const check = () => {
        for (const title of document.querySelectorAll('dialog h2, [role="dialog"] h2')) {
          if (!DSH_WELCOME.includes(title.textContent.trim())) continue
          const box = title.closest('dialog, [role="dialog"]')
          const veil = box && box.closest('[role="presentation"]')
          for (const el of [box, veil]) if (el) el.style.visibility = 'hidden'
          const go = box && box.querySelector('button:not([disabled])')
          if (go) go.click()
        }
      }
      check()
      const watch = new MutationObserver(check)
      watch.observe(document.body, { subtree: true, childList: true })
      return () => watch.disconnect()
    }

    // 教案模式会话里隐藏技术层：思考草稿（在想的那一刻换成“正在想”）；
    // 除思维链、提问、交付文件以外的工具行
    const LESSON = `[data-slot="main.conversation"]:has([data-bkc-mode="${LESSON_PRESET}"])`
    const THINK = `${LESSON} [data-chat-flow] [data-variant="think"]`
    // 写教案、改教案的那一行留着：带“+ / −”的改动是“真改了”的凭据，不能当技术内容藏掉
    const TECH = ':not(:has(.bkc-step, [data-tool="ask_user_question"], [data-tool="present"], [data-tool="write"], [data-tool="edit"]))'
    // dsh 自带的技术动作（读文件、运行命令、联网搜索）正在做、又是最新一行时，显示成“正在想”
    const BUSY = `${LESSON} [data-chat-flow] > [data-chat-flow-kind="tool-call"]:last-child${TECH}:has([data-state="running"], [data-state="preparing"])`
    // 简单任务、PPT、游戏模式会露出英文的“思考”草稿，使用的人会去读它，受它干扰。
    // 思考草稿在所有模式都藏起来（在想的那一刻照样显示“正在想”）；工具行只在教案模式藏，别的模式照旧
    const ANY = '[data-slot="main.conversation"]'
    const THINK_ANY = `${ANY} [data-chat-flow] [data-variant="think"]`
    const CSS = `
${ANY} [data-chat-flow-kind="assistant-step"][data-chat-group-part="reasoning"]:not(:has([data-variant="think"][data-state="running"])),
${THINK_ANY}:not([data-state="running"]),
${LESSON} [data-chat-flow-kind="tool-call"]${TECH} {
  display: none;
}
${THINK_ANY}[data-state="running"], ${BUSY} { display: block; position: relative; min-height: 30px; }
${THINK_ANY}[data-state="running"] > *, ${BUSY} > * { visibility: hidden; max-height: 30px; overflow: hidden; }
${THINK_ANY}[data-state="running"]::before, ${BUSY}::before {
  content: "正在想"; position: absolute; left: 34px; top: 4px;
  font-size: 12.5px; font-weight: 500; line-height: 22px;
  color: var(--dsw-alias-state-business-primary); animation: bkc-pulse 1.4s ease-in-out infinite;
}
${THINK_ANY}[data-state="running"]::after, ${BUSY}::after {
  content: ""; position: absolute; left: 8px; top: 9px; width: 12px; height: 12px; border-radius: 50%;
  background: var(--dsw-alias-state-business-primary); animation: bkc-halo 1.5s ease-out infinite;
}

.bkc-root { display: flex; flex-direction: column; min-width: 0; font-family: var(--dsw-font-family); }

.bkc-step { position: relative; --c: var(--dsw-alias-label-caption); }
.bkc-step[data-tag="check"] { --c: var(--dsw-alias-state-success-primary); }
.bkc-step[data-tag="choose"] { --c: var(--dsw-alias-state-business-primary); }
.bkc-step[data-tag="revise"] { --c: var(--dsw-alias-state-warn-primary); }
.bkc-step[data-tag="you"] { --c: var(--dsw-alias-label-primary); }
.bkc-step[data-weight="minor"] { --c: var(--dsw-alias-label-caption); }
.bkc-step.bkc-thinking { --c: var(--dsw-alias-state-business-primary); }
.bkc-step::before { content: ""; position: absolute; left: 13px; top: -7px; bottom: -7px; width: 2px; background: var(--dsw-alias-border-l2); }
.bkc-srow { position: relative; display: grid; grid-template-columns: 5.6em minmax(0, 1fr) auto; column-gap: 12px;
  align-items: baseline; padding: 4px 8px 4px 34px; border-radius: 8px; outline: none; }
.bkc-srow[data-expandable] { cursor: pointer; }
.bkc-srow[data-expandable]:hover, .bkc-srow:focus-visible { background: var(--dsw-alias-interactive-bg-hover); }
.bkc-dot { position: absolute; left: 8px; top: 12px; width: 12px; height: 12px; border-radius: 50%; background: var(--c); }
.bkc-step[data-weight="minor"] .bkc-dot { left: 10px; top: 14px; width: 8px; height: 8px; }
.bkc-thinking .bkc-dot { animation: bkc-halo 1.5s ease-out infinite; }
.bkc-tag { font-size: 12.5px; font-weight: 500; color: var(--c); white-space: nowrap; }
.bkc-step[data-weight="minor"] .bkc-tag { font-weight: 400; }
.bkc-main { min-width: 0; overflow-wrap: anywhere; }
.bkc-step .bkc-title { font-size: var(--dsh-content-font-size, 15px); font-weight: 500; line-height: 1.7; color: var(--dsw-alias-label-primary); }
.bkc-step[data-weight="minor"] .bkc-title { font-size: var(--dsh-content-font-size-secondary, 13px); font-weight: 400; color: var(--dsw-alias-label-secondary); }
.bkc-thinking .bkc-title { font-size: var(--dsh-content-font-size-secondary, 13px); font-weight: 400; color: var(--dsw-alias-label-secondary); }
.bkc-step[data-depth="1"] .bkc-srow { padding-left: 52px; }
.bkc-step[data-depth="1"] .bkc-detail { margin-left: 52px; }
.bkc-end { display: inline-flex; gap: 10px; align-items: baseline; white-space: nowrap; }
.bkc-sec { font-size: 12px; color: var(--dsw-alias-label-tertiary); background: var(--dsw-alias-interactive-bg-hover); border-radius: 999px; padding: 1px 10px; }
.bkc-time { font-size: 11px; color: var(--dsw-alias-label-caption); font-variant-numeric: tabular-nums; opacity: 0; transition: opacity 150ms ease; }
.bkc-srow:hover .bkc-time, .bkc-step[data-open] .bkc-time { opacity: 1; }
.bkc-more { display: inline-block; margin-left: 6px; color: var(--dsw-alias-label-caption); transition: transform 200ms ease; }
.bkc-step[data-open] .bkc-more { transform: rotate(90deg); }
.bkc-typing::after { content: "▍"; margin-left: 1px; color: var(--c); animation: bkc-blink 1s steps(1) infinite; }
.bkc-fresh { animation: bkc-rise 450ms cubic-bezier(.2, .7, .2, 1) both; }
.bkc-dots { display: inline-flex; gap: 4px; margin-left: 8px; vertical-align: middle; }
.bkc-dots i { width: 5px; height: 5px; border-radius: 50%; background: var(--c); opacity: .25; animation: bkc-bounce 1.2s ease-in-out infinite; }
.bkc-dots i:nth-child(2) { animation-delay: .15s; }
.bkc-dots i:nth-child(3) { animation-delay: .3s; }

.bkc-detail { margin: 2px 0 10px 34px; padding: 12px 14px; border: 0.5px solid var(--dsw-alias-border-l2); border-radius: 12px;
  background: var(--dsw-alias-bg-base); font-size: var(--dsh-content-font-size-secondary, 13px); line-height: 1.8;
  color: var(--dsw-alias-label-secondary); animation: bkc-rise 300ms ease both; }
.bkc-cap { font-size: 12px; color: var(--dsw-alias-label-tertiary); }
.bkc-reason { color: var(--dsw-alias-label-secondary); }
.bkc-items { margin: 0; padding-left: 1.2em; }
.bkc-items li + li { margin-top: 2px; }
.bkc-opts { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; margin: 8px 0 12px; }
.bkc-opt { border: 0.5px solid var(--dsw-alias-border-l3); border-radius: 10px; padding: 10px 12px; }
.bkc-opt[data-chosen] { border-color: var(--dsw-alias-state-business-primary); box-shadow: inset 0 0 0 1px var(--dsw-alias-state-business-primary); }
.bkc-opt-name { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-weight: 500; color: var(--dsw-alias-label-primary); margin-bottom: 4px; }
.bkc-mine { white-space: nowrap; flex: none; font-size: 11px; color: var(--dsw-alias-label-tertiary); border: 1px dashed var(--dsw-alias-label-caption); border-radius: 999px; padding: 0 6px; }
.bkc-opt-why { font-size: 12px; color: var(--dsw-alias-label-secondary); margin-top: 2px; }
.bkc-opt-risk { font-size: 12px; color: var(--dsw-alias-label-tertiary); margin-top: 2px; }
.bkc-opt-name em { font-style: normal; font-size: 11.5px; margin-left: auto; padding: 0 8px; border-radius: 999px;
  color: var(--dsw-alias-state-business-primary); background: var(--dsw-alias-state-business-tertiary); white-space: nowrap; }
.bkc-cond { display: grid; grid-template-columns: 18px minmax(0, 1fr); column-gap: 8px; margin-top: 5px; line-height: 1.6; }
.bkc-cond small { display: block; font-size: 12px; color: var(--dsw-alias-label-tertiary); }
.bkc-mark { width: 17px; height: 17px; border-radius: 50%; display: grid; place-items: center; font-size: 11px; margin-top: 2px; }
.bkc-mark[data-state="met"] { color: var(--dsw-alias-state-success-primary); background: color-mix(in srgb, var(--dsw-alias-state-success-primary) 15%, transparent); }
.bkc-mark[data-state="unmet"] { color: var(--dsw-alias-state-error-primary); background: color-mix(in srgb, var(--dsw-alias-state-error-primary) 14%, transparent); }
.bkc-mark[data-state="unknown"] { color: var(--dsw-alias-label-tertiary); background: var(--dsw-alias-interactive-bg-hover); }
.bkc-kv { display: grid; grid-template-columns: 3em minmax(0, 1fr); column-gap: 10px; row-gap: 6px; margin: 8px 0 0; }
.bkc-kv dt { font-size: 12.5px; color: var(--dsw-alias-label-tertiary); padding-top: 1px; }
.bkc-kv dt[data-k="choice"] { color: var(--dsw-alias-state-business-primary); font-weight: 500; }
.bkc-kv dt[data-k="risk"] { color: var(--dsw-alias-state-warn-label); }
.bkc-kv dt[data-k="red"] { color: var(--dsw-alias-state-error-primary); }
.bkc-kv dd { margin: 0; color: var(--dsw-alias-label-primary); }
.bkc-src { margin-top: 12px; padding-top: 8px; border-top: 0.5px dashed var(--dsw-alias-border-l3); }
.bkc-detail > .bkc-src:first-child { margin-top: 0; padding-top: 0; border-top: none; }
.bkc-bookmark { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: 10px; margin-top: 6px; }
.bkc-bookmark[role="button"] { cursor: pointer; border-radius: 8px; padding: 4px 6px; margin-left: -6px; margin-right: -6px; }
.bkc-bookmark[role="button"]:hover { background: var(--dsw-alias-interactive-bg-hover); }
.bkc-bookmark[role="button"]:focus-visible { outline: 2px solid var(--dsw-alias-state-business-primary); outline-offset: 1px; }
.bkc-open { margin-left: 8px; color: var(--dsw-alias-state-business-primary); white-space: nowrap; }
.bkc-bm { align-self: start; margin-top: 3px; padding: 0 6px; border-radius: 4px; font-size: 11.5px;
  color: var(--dsw-alias-state-business-primary); background: var(--dsw-alias-state-business-tertiary); }
.bkc-quote { color: var(--dsw-alias-label-primary); }
.bkc-did { font-size: 12px; color: var(--dsw-alias-label-secondary); }
.bkc-where { font-size: 12px; color: var(--dsw-alias-label-tertiary); }
.bkc-err { color: var(--dsw-alias-state-error-primary); }

.bkc-row { display: grid; grid-template-columns: 36px minmax(0, 1fr) auto; column-gap: 8px; align-items: start; padding: 0 4px;
  border-radius: 6px; font-size: var(--dsh-content-font-size-secondary, 13px); line-height: calc(22px + var(--dsh-content-font-delta, 0px)); }
.bkc-row[data-expandable] { cursor: pointer; }
.bkc-row[data-expandable]:hover { background: var(--dsw-alias-interactive-bg-hover); }
.bkc-qtime { font-size: 11px; color: var(--dsw-alias-label-caption); font-variant-numeric: tabular-nums; }
.bkc-quiet-title { color: var(--dsw-alias-label-tertiary); }
.bkc-row[data-expandable]:hover .bkc-quiet-title { color: var(--dsw-alias-label-primary); }
.bkc-quiet-more { color: var(--dsw-alias-label-caption); }
.bkc-running { animation: bkc-pulse 1.4s ease-in-out infinite; }
.bkc-qdetail { margin: 4px 0 8px 44px; padding: 10px 12px; border: 0.5px solid var(--dsw-alias-border-l2); border-radius: 10px;
  background: var(--dsw-alias-bg-base); font-size: var(--dsh-content-font-size-secondary, 13px); line-height: 1.7; color: var(--dsw-alias-label-secondary); }
.bkc-pre { white-space: pre-wrap; font-size: 12px; max-height: 360px; overflow: auto; }

.bkc-redo { color: var(--dsw-alias-state-warn-primary); opacity: .85; }
.bkc-logo { display: inline-grid; place-items: center; flex: none; border-radius: 24%; line-height: 1; font-weight: 600;
  color: #ffffff; background: var(--dsw-alias-state-business-primary); }
.bkc-brand { display: inline-flex; align-items: center; gap: 8px; font-size: 14px; color: var(--dsw-alias-label-primary); white-space: nowrap; }
.bkc-brand b { font-weight: 600; }
.bkc-logout { display: block; padding: 6px 10px; border-radius: 8px; font-size: 12.5px; text-decoration: none; white-space: nowrap;
  color: var(--dsw-alias-label-secondary); }
.bkc-logout:hover { background: var(--dsw-alias-interactive-bg-hover); color: var(--dsw-alias-label-primary); }
.bkc-brand i { width: 1px; height: 12px; background: var(--dsw-alias-border-l3); }
.bkc-brand > span { color: var(--dsw-alias-label-secondary); }
.bkc-logo-img { display: inline-block; object-fit: cover; border-radius: 24%; background: none; }
.bkc-hero { display: inline-flex; align-items: center; gap: 14px; }
.bkc-hero-logo { height: 76px; width: auto; display: block; }
.bkc-hero-bar { width: 1px; height: 30px; background: var(--dsw-alias-border-l3); }
.bkc-hero-product { font-size: 26px; font-weight: 500; letter-spacing: 2px; color: var(--dsw-alias-label-secondary); white-space: nowrap; }
.bkc-hero .bkc-brand { font-size: 26px; gap: 14px; }
.bkc-hero .bkc-brand i { height: 22px; }
span:has(> [data-slot="conversation.hero.brand.mark"] > .bkc-hero) + span { display: none; }

@keyframes bkc-rise { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
@keyframes bkc-pulse { 0%, 100% { opacity: 1; } 50% { opacity: .45; } }
@keyframes bkc-blink { 50% { opacity: 0; } }
@keyframes bkc-bounce { 0%, 80%, 100% { opacity: .25; transform: translateY(0); } 40% { opacity: 1; transform: translateY(-3px); } }
@keyframes bkc-halo {
  from { box-shadow: 0 0 0 0 color-mix(in srgb, var(--dsw-alias-state-business-primary) 45%, transparent); }
  to { box-shadow: 0 0 0 9px color-mix(in srgb, var(--dsw-alias-state-business-primary) 0%, transparent); }
}
`

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.effect(() => {
          const el = document.createElement('style')
          el.setAttribute('data-beike-chain-cards', '')
          el.textContent = CSS
          document.head.appendChild(el)
          return () => { el.remove() }
        }, 'beike-chain-cards: styles')
        ctx.effect(keepTitle, 'beike-chain-cards: title')
        ctx.effect(skipDshWelcome, 'beike-chain-cards: skip dsh welcome')
        ctx.slots.inject('tool.call.toolview', function* () {
          for (const raw of Object.keys(STEPS).concat(Object.keys(QUIET))) {
            yield ctx.slots.register({ name: 'tool.call.toolview', key: CHAIN + raw }, ChainToolView)
          }
          for (const raw of Object.keys(QUIET)) {
            yield ctx.slots.register({ name: 'tool.call.toolview', key: LOOKUP + raw }, ChainToolView)
          }
          yield ctx.slots.register({ name: 'tool.call.toolview', key: VOICE + 'media_voice' }, ChainToolView)
          yield ctx.slots.register({ name: 'tool.call.toolview', key: PDF + 'pdf_view' }, ChainToolView)
        })
        ctx.slots.inject('conversation.session.header.actions', () => ctx.slots.register({
          name: 'conversation.session.header.actions', id: 'beike-mode-mark', order: 100,
        }, ModeMark))
        ctx.slots.inject('sidebar.brand.mark', () => ctx.slots.register({ name: 'sidebar.brand.mark' }, BrandMark))
        ctx.slots.inject('sidebar.brand.name', () => ctx.slots.register({ name: 'sidebar.brand.name' }, BrandName))
        ctx.slots.inject('sidebar.footer.action', () => ctx.slots.register({ name: 'sidebar.footer.action', id: 'beike-logout', order: 100 },
          LogoutButton))
        ctx.slots.inject('conversation.hero.brand.mark', () => ctx.slots.register({ name: 'conversation.hero.brand.mark' }, HeroBrand))
      },
    }
  },
})
