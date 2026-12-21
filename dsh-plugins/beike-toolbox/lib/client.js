/*
 * 小工具 · 浏览器这一半：网页上的一块小工具格子，点进去就能做预设好的活动。
 *
 * 设计思路：常规任务用快捷工具，老师选好内容和模板就能用；要改难度、换内容再让备课助理接着改。
 * 两边共用同一份课的内容（课包：词表、原材料、成品）和同一套制作工具（toolbox_cli.py ↔ chain_mcp.py）。
 *
 * 三处：
 *   - 新会话页（还没开始的会话）：输入框上方一块小工具格子（conversation.input.dock）。dsh 在新会话页只给输入框上方留了位置。
 *   - 对话进行中：输入框里左边一个“小工具”按钮（conversation.input.left）。
 *   - 点开以后都在右侧抽屉里做（shell.overlay）：本课词表、查等级、加拼音、做词卡、做练习。
 * 用的是眼前这个对话所在的那节课（“我的备课”里的一节）：每次都把对话的编号带给服务器，服务器去查是哪节课；
 * 换了对话（换了课），抽屉里的内容跟着换。
 * 出题、排版、查表都是程序做；只有词卡配图要生图。做好的都存进这节课，“让助理继续改”把一句开头写进输入框，
 * 老师接着说要怎么改。不改 dsh 源码。
 */
window.__ModuleLoader__.load({
  id: '@beike/dsh-client-ui-beike-toolbox',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const api = (path) => new URL(path, document.baseURI).href
    const SIMPLE = 'beike-simple'
    const TOOLS = [
      { id: 'words', mark: '词', name: '本课词表', desc: '找生词、定拼音' },
      { id: 'level', mark: '级', name: '查等级', desc: '词、语法点几级' },
      { id: 'pinyin', mark: '拼', name: '加拼音', desc: '按等级标准注音' },
      { id: 'exercise', mark: '练', name: '做练习', desc: '挖空·排序·配对' },
      { id: 'cards', mark: '卡', name: '做词卡', desc: '讲解·认读·回忆' },
      { id: 'copybook', mark: '字', name: '做字帖', desc: '米字格·描红·笔顺' },
      { id: 'uno', mark: '牌', name: '中文 UNO', desc: '同色或同词出牌' },
      { id: 'radical', mark: '部', name: '部首卡', desc: '部首标颜色·拆开' },
    ]
    let remote = null

    // 格子、按钮（跟着会话）和抽屉之间的共享状态：开没开、在哪一页、眼前这个会话（写输入框要用）
    const ui = (() => {
      let state = { open: false, view: 'home', session: null }
      const listeners = new Set()
      return {
        get: () => state,
        set(patch) { state = Object.assign({}, state, patch); listeners.forEach(fn => fn()) },
        subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
      }
    })()
    const open = view => ui.set({ open: true, view })

    const sessionOf = () => { const s = ui.get().session; return s && s.id ? String(s.id) : '' }
    async function call(action, args) {
      const session = sessionOf()
      let res
      try {
        res = await fetch(api('api/beike.toolbox'), {
          method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ action, args: args || {}, session }),
        })
      } catch (_e) {
        throw new Error('没连上服务器，请再试一次。')
      }
      let data = null
      try { data = await res.json() } catch (_e) { /* 下面统一报错 */ }
      if (!data) throw new Error('服务器没回话，请再试一次。')
      if (!data.ok) throw new Error(data.error || '没做成，请再试一次。')
      data.forSession = session   // 哪个对话（哪节课）的回复：换了对话以后来晚的旧回复不认
      // 词表动了：告诉课件那边（输入框上方的课件标签）再看一次哪几页用的是旧词
      if (CHANGES_WORDS.has(action)) window.dispatchEvent(new CustomEvent('beike:lesson-changed'))
      return data
    }
    const CHANGES_WORDS = new Set(['words_add', 'word_update', 'word_remove', 'refresh'])
    const fileUrl = abs => api('api/file?path=' + encodeURIComponent(abs))
    const baseName = path => String(path || '').split(/[\\/]/).pop()

    // 眼前这个会话：还没开始（blank）没有、是哪个模式
    function useSeat(props) {
      const seat = typeof props.useSessions === 'function'
        ? props.useSessions((state) => {
          const one = state && state.byId && props.sessionId !== undefined ? state.byId[props.sessionId] : undefined
          if (!one) return ''
          return (one.blank ? 'blank|' : 'started|') + ((one.projectionValues && one.projectionValues.agentPreset) || '')
        })
        : ''
      const info = { blank: seat.startsWith('blank|'), preset: seat.split('|')[1] || '' }
      React.useEffect(() => {
        ui.set({ session: { id: props.sessionId, blank: info.blank, preset: info.preset, inputActions: props.inputActions || null } })
      }, [props.sessionId, info.blank, info.preset, props.inputActions])
      return info
    }

    /** “让助理继续改”：把一句开头写进输入框，老师接着说怎么改。只有“简单任务”的助理有这些工具。 */
    async function askAssistant(line) {
      const s = ui.get().session
      if (!s || !s.inputActions || typeof s.inputActions.setDraft !== 'function') return '先新建一个对话，再点这里。'
      if (s.preset !== SIMPLE) {
        if (!s.blank) {
          try { await window.navigator.clipboard.writeText(line) } catch (_e) { /* 复制不了就只提示 */ }
          return '这个对话不是“简单任务”，助理改不了这份材料。这句话已经复制好了：新建一个“简单任务”对话，粘贴后说要怎么改。'
        }
        try {
          const switched = remote && remote.agentPresets ? await remote.agentPresets.select(s.id, SIMPLE) : null
          if (!switched || switched.ok === false) return '没切到“简单任务”，请在上面选“简单任务”再点一次。'
          try { window.localStorage.setItem('beike-modes:last', SIMPLE) } catch (_e) { /* 记不住就算了 */ }
        } catch (_e) {
          return '没连上服务器，请再点一次。'
        }
      }
      s.inputActions.setDraft(line)
      ui.set({ open: false })
      return ''
    }

    // ── 小零件 ─────────────────────────────────────────
    function Seg({ items, value, onChange }) {
      return h('div', { className: 'bkt-seg', role: 'radiogroup' }, items.map(([key, label]) => h('button', {
        key, type: 'button', role: 'radio', 'aria-checked': key === value, className: key === value ? 'on' : '',
        onClick: () => onChange(key) }, label)))
    }
    function Field({ label, children, hint }) {
      return h('div', { className: 'bkt-field' }, h('div', { className: 'bkt-label' }, label), children,
        hint ? h('div', { className: 'bkt-hint' }, hint) : null)
    }
    function Download({ abs, label }) {
      if (!abs) return null
      return h('a', { className: 'bkt-dl', href: fileUrl(abs), download: baseName(abs) }, label || '下载 ' + baseName(abs))
    }
    // 提示行一直占着一行的位置：提示出现、消失时下面的表格不跟着跳
    function Status({ busy, error, message }) {
      if (busy) return h('div', { className: 'bkt-status bkt-busy' }, busy)
      if (error) return h('div', { className: 'bkt-status bkt-err', role: 'alert' }, error)
      return h('div', { className: 'bkt-status bkt-ok' }, message || '')
    }
    /** 一个页面上的操作：显示“正在……”、成功的提示或出错原因。只认最后一次操作的结果——
     *  前一个操作慢、后一个先做完时，不会让前一个的提示盖掉后一个的。 */
    function useRunner() {
      const [busy, setBusy] = React.useState('')
      const [error, setError] = React.useState('')
      const [message, setMessage] = React.useState('')
      const seq = React.useRef(0)
      const run = async (label, fn) => {
        const id = ++seq.current
        const latest = () => seq.current === id
        setBusy(label)
        setError('')
        setMessage('')
        try {
          await fn(msg => { if (latest()) setMessage(msg) })
        } catch (e) {
          if (latest()) setError(e && e.message ? e.message : String(e))
        } finally {
          if (latest()) setBusy('')
        }
      }
      // 别处做完的事在这一行报一声（改题目、改卡片的小框做完就收起来了，结果说在这里）
      const tell = (msg) => { seq.current += 1; setBusy(''); setError(''); setMessage(msg) }
      return { busy, error, message, run, tell }
    }
    function Notes({ title, items, warn }) {
      if (!items || !items.length) return null
      return h('div', { className: warn ? 'bkt-notes bkt-warn' : 'bkt-notes' }, h('div', { className: 'bkt-label' }, title),
        h('ul', null, items.map((line, i) => h('li', { key: i }, line))))
    }
    function AskButton({ line }) {
      const [tip, setTip] = React.useState('')
      return h(React.Fragment, null,
        h('button', { type: 'button', className: 'bkt-btn', onClick: async () => setTip(await askAssistant(line)) }, '让助理继续改'),
        tip ? h('div', { className: 'bkt-hint' }, tip) : null)
    }
    function levelText(levels) { return levels && levels.length ? levels.join('、') : '表外' }
    /** 页面小图：点一下看大图，再点一下收起。 */
    function Shot({ src, alt }) {
      const [big, setBig] = React.useState(false)
      return h(React.Fragment, null,
        h('button', { type: 'button', className: 'bkt-shot', title: '点一下看大图', onClick: () => setBig(true) },
          h('img', { className: 'bkt-page', src, alt })),
        big ? h('div', { className: 'bkt-zoom', role: 'dialog', 'aria-label': alt + '（大图）', onClick: () => setBig(false) },
          h('div', { className: 'bkt-zoom-tip' }, '点任意地方收起'), h('img', { src, alt })) : null)
    }

    // ── 首页格子、对话里的按钮 ─────────────────────────────
    function Tiles() {
      return h('div', { className: 'bkt-tiles' }, TOOLS.map(t => h('button', {
        key: t.id, type: 'button', className: 'bkt-tile', onClick: () => open(t.id) },
      h('span', { className: 'bkt-mark', 'aria-hidden': true }, t.mark),
      h('span', { className: 'bkt-name' }, t.name),
      h('span', { className: 'bkt-desc' }, t.desc))))
    }
    function ToolboxHome(props) {
      const seat = useSeat(props)
      if (!seat.blank) return null
      return h('div', { className: 'bkt-home', 'data-beike-toolbox': '' },
        h('div', { className: 'bkt-home-head' }, h('b', null, '小工具'), h('span', null, '点开直接做，做好的存进这节课')),
        h(Tiles))
    }
    function ToolboxEntry(props) {
      const seat = useSeat(props)
      if (seat.blank) return null
      return h('button', { type: 'button', className: 'bkt-entry', title: '小工具：' + TOOLS.map(t => t.name).join('、'),
        'data-beike-toolbox-entry': '', onClick: () => open('home') }, '小工具')
    }

    // ── 抽屉里的几页 ─────────────────────────────────────
    function HomeView({ lesson }) {
      const materials = (lesson && lesson.materials) || []
      const affected = (lesson && lesson.affected) || []
      return h(React.Fragment, null,
        h(Tiles),
        affected.length ? h('div', { className: 'bkt-notes bkt-warn' },
          '词表改过，有 ' + affected.length + ' 份成品用的还是旧的。',
          h('button', { type: 'button', className: 'bkt-link', onClick: () => ui.set({ view: 'words' }) }, '去“本课词表”看看 ›')) : null,
        materials.length ? h('div', { className: 'bkt-section' }, h('div', { className: 'bkt-label' }, '这节课做好的'),
          h('ul', { className: 'bkt-list' }, materials.slice(0, 8).map(m => h('li', { key: m.id },
            h('span', null, m.title + ' · 第 ' + m.version + ' 版'),
            (m.files_abs || []).map((abs, i) => h(Download, { key: i, abs, label: m.kind === '练习' ? (i ? '教师版' : '学生版') : '下载' })))))) : null)
    }

    function WordRow({ word, onSaved, runner }) {
      const [pinyin, setPinyin] = React.useState(word.pinyin)
      const [english, setEnglish] = React.useState(word.english)
      const [picture, setPicture] = React.useState(word.picture)
      React.useEffect(() => { setPinyin(word.pinyin); setEnglish(word.english); setPicture(word.picture) }, [word.rev, word.pinyin, word.english, word.picture])
      const save = (field, value) => {
        if (value === word[field] && field !== 'pinyin') return
        if (field === 'pinyin' && value === word.pinyin) return
        runner.run('正在保存……', async () => onSaved(await call('word_update', { id: word.id, fields: { [field]: value } })))
      }
      const enter = (field, value) => e => { if (e.key === 'Enter') { e.preventDefault(); save(field, value) } }
      return h('tr', { 'data-word': word.id },
        h('td', { className: 'bkt-hz' }, word.hanzi),
        h('td', null,
          h('input', { className: 'bkt-in bkt-py', value: pinyin, 'aria-label': word.hanzi + '的拼音', onChange: e => setPinyin(e.target.value),
            onBlur: () => save('pinyin', pinyin), onKeyDown: enter('pinyin', pinyin) }),
          word.pinyin_confirmed
            ? h('div', { className: 'bkt-src bkt-sure' }, '✓ 老师确认过')
            : h('div', { className: 'bkt-src' }, word.pinyin_source,
              h('button', { type: 'button', className: 'bkt-link', onClick: () => runner.run('正在保存……', async () => onSaved(
                await call('word_update', { id: word.id, fields: { pinyin: word.pinyin } }))) }, '确认')),
          (word.notes || []).length ? h('div', { className: 'bkt-src bkt-warn' }, word.notes.join('；')) : null),
        h('td', { className: 'bkt-lv' }, levelText(word.levels)),
        h('td', null, h('input', { className: 'bkt-in', value: english, placeholder: '英文', 'aria-label': word.hanzi + '的英文',
          onChange: e => setEnglish(e.target.value), onBlur: () => save('english', english), onKeyDown: enter('english', english) })),
        h('td', null, h('input', { className: 'bkt-in', value: picture, placeholder: '插图画什么（可不填）', 'aria-label': word.hanzi + '的插图',
          onChange: e => setPicture(e.target.value), onBlur: () => save('picture', picture), onKeyDown: enter('picture', picture) })),
        h('td', null, h('button', { type: 'button', className: 'bkt-x', title: '从词表删掉', 'aria-label': '删掉' + word.hanzi,
          onClick: () => runner.run('正在删……', async () => onSaved(await call('word_remove', { id: word.id }))) }, '×')))
    }

    function WordsView({ lesson, setLesson }) {
      const runner = useRunner()
      const [title, setTitle] = React.useState((lesson && lesson.title) || '')
      const [text, setText] = React.useState('')
      const [found, setFound] = React.useState(null)
      const [picked, setPicked] = React.useState({})
      const [one, setOne] = React.useState('')
      React.useEffect(() => { setTitle((lesson && lesson.title) || '') }, [lesson && lesson.title])
      if (!lesson) return h('div', { className: 'bkt-hint' }, '正在打开这节课……')
      const words = lesson.words || []
      const chosen = Object.keys(picked).filter(k => picked[k])
      return h(React.Fragment, null,
        h(Field, { label: '这节课叫' },
          h('div', { className: 'bkt-row' },
            h('input', { className: 'bkt-in', value: title, placeholder: '比如：买水果', 'aria-label': '这节课的名字', onChange: e => setTitle(e.target.value) }),
            h('button', { type: 'button', className: 'bkt-btn', onClick: () => runner.run('正在保存……', async (say) => {
              setLesson(await call('title', { title })); say('名字存好了，做词卡、做练习默认用它。')
            }) }, '保存'))),
        h(Field, { label: '从课文里找词', hint: '按《等级标准》词表切词，标上等级和拼音；点选要的词，加进词表。' },
          h('textarea', { className: 'bkt-in bkt-area', rows: 4, value: text, placeholder: '把课文或对话贴在这里', 'aria-label': '课文或对话',
            onChange: e => setText(e.target.value) }),
          h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn', onClick: () => runner.run('正在找词……', async () => {
            const d = await call('candidates', { text })
            setFound(d.candidates)
            setPicked({})
          }) }, '找出词语'))),
        found ? h('div', { className: 'bkt-section' },
          found.length ? h('div', { className: 'bkt-chips' }, found.map(c => h('button', {
            key: c.hanzi, type: 'button', disabled: c.in_list,
            className: 'bkt-chip' + (picked[c.hanzi] ? ' on' : '') + (c.in_list ? ' done' : ''),
            title: c.in_list ? '已经在词表里' : c.pinyin + ' · ' + levelText(c.levels),
            onClick: () => setPicked(Object.assign({}, picked, { [c.hanzi]: !picked[c.hanzi] })) },
          h('span', null, c.hanzi), h('small', null, c.in_list ? '已在词表' : [c.pinyin, levelText(c.levels)].filter(Boolean).join(' '))))) : h('div', { className: 'bkt-hint' }, '没找到词。'),
          h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: !chosen.length,
            onClick: () => runner.run('正在加进词表……', async (say) => {
              const d = await call('words_add', { items: chosen.map(hanzi => ({ hanzi })) })
              setLesson(d)
              setFound(found.map(c => Object.assign({}, c, { in_list: c.in_list || Boolean(picked[c.hanzi]) })))
              setPicked({})
              say('加进词表了：' + chosen.join('、'))
            }) }, '加进词表（' + chosen.length + ' 个）'))) : null,
        h(Field, { label: '自己加一个词' },
          h('div', { className: 'bkt-row' },
            h('input', { className: 'bkt-in', value: one, placeholder: '比如：多少钱', 'aria-label': '要加的词', onChange: e => setOne(e.target.value) }),
            h('button', { type: 'button', className: 'bkt-btn', disabled: !one.trim(), onClick: () => runner.run('正在加进词表……', async () => {
              setLesson(await call('words_add', { items: [{ hanzi: one.trim() }] })); setOne('')
            }) }, '加进词表'))),
        h(Status, runner),
        h('div', { className: 'bkt-section' },
          h('div', { className: 'bkt-label' }, '词表（' + words.length + ' 个）· 拼音、英文、插图点一下就能改'),
          words.length ? h('table', { className: 'bkt-table' },
            h('thead', null, h('tr', null, ['汉字', '拼音', '等级', '英文', '插图画什么', ''].map((t, i) => h('th', { key: i }, t)))),
            h('tbody', null, words.map(w => h(WordRow, { key: w.id, word: w, runner, onSaved: setLesson }))))
            : h('div', { className: 'bkt-hint' }, '还没有词。贴一段课文找词，或者自己加。')),
        (lesson.affected || []).length ? h('div', { className: 'bkt-section bkt-notes bkt-warn' },
          h('div', { className: 'bkt-label' }, '这些成品用的还是改之前的词'),
          h('ul', null, lesson.affected.map(a => h('li', { key: a.id, 'data-affected': a.kind },
            (a.kind === '课件' || a.kind === '教案' ? a.kind + '《' + a.title + '》' : a.title) + ' · 第 ' + a.version + ' 版：'
              + a.words.map(w => (w.hanzi || w.id) + w.what).join('，') + ' ',
            a.kind === '教案'
              ? h('span', { className: 'bkt-hint' }, '教案里的字程序不替你改：到教案对话里让助理按现在的词表改。')
              : h('button', { type: 'button', className: 'bkt-btn', onClick: () => runner.run(a.kind === '课件' ? '正在按新词表更新课件……' : '正在按新词表重做……', async (say) => {
                const d = await call('refresh', { id: a.id })
                setLesson(await call('lesson'))
                say(d.message || ('重做好了：' + (d.name || baseName(d.student)) + '（旧版留着）'))
              }) }, a.kind === '课件' ? '按新词表更新课件' : '重做一版'))))) : null)
    }

    function LevelView({ lesson, setLesson }) {
      const runner = useRunner()
      const [text, setText] = React.useState('')
      const [rows, setRows] = React.useState(null)
      return h(React.Fragment, null,
        h(Field, { label: '要查的词或语法点（几个之间用空格隔开）' },
          h('div', { className: 'bkt-row' },
            h('input', { className: 'bkt-in', value: text, placeholder: '苹果 香蕉 一共', 'aria-label': '要查的词',
              onChange: e => setText(e.target.value), onKeyDown: e => { if (e.key === 'Enter') e.currentTarget.nextSibling.click() } }),
            h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: !text.trim(), onClick: () => runner.run('正在查……', async () => {
              setRows((await call('level', { text })).rows)
            }) }, '查'))),
        h(Status, runner),
        rows ? h('table', { className: 'bkt-table' },
          h('thead', null, h('tr', null, ['词', '拼音', '等级', ''].map((t, i) => h('th', { key: i }, t)))),
          h('tbody', null, rows.map(r => h('tr', { key: r.term },
            h('td', { className: 'bkt-hz' }, r.term),
            h('td', { className: 'bkt-py' }, r.pinyin),
            h('td', null, r.levels.length ? (r.kind === '语法点' ? '语法点 · ' : '') + r.levels.join('、') : h('span', { className: 'bkt-src' }, r.note || '表外')),
            h('td', null, r.kind === '词' && /[㐀-鿿]/.test(r.term) ? h('button', {
              type: 'button', className: 'bkt-btn', disabled: r.in_list || (lesson && (lesson.words || []).some(w => w.hanzi === r.term)),
              onClick: () => runner.run('正在加进词表……', async () => {
                setLesson(await call('words_add', { items: [{ hanzi: r.term }] }))
                setRows(rows.map(x => x.term === r.term ? Object.assign({}, x, { in_list: true }) : x))
              }) }, r.in_list ? '已在词表' : '加进词表') : null))))) : null,
        rows ? h('div', { className: 'bkt-hint' }, '依据：《国际中文教育中文水平等级标准》词汇表、语法点表') : null)
    }

    function PinyinView() {
      const runner = useRunner()
      const [text, setText] = React.useState('')
      const [out, setOut] = React.useState(null)
      const [copied, setCopied] = React.useState(false)
      return h(React.Fragment, null,
        h(Field, { label: '要注音的句子', hint: '词的读音先查《等级标准》词表（读音、轻声照表，一个音节一个空格），表里没有的字程序逐字注。' },
          h('textarea', { className: 'bkt-in bkt-area', rows: 3, value: text, placeholder: '你好，苹果多少钱？', 'aria-label': '要注音的句子',
            onChange: e => setText(e.target.value) }),
          h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: !text.trim(),
            onClick: () => runner.run('正在注音……', async () => { setOut(await call('pinyin', { text })); setCopied(false) }) }, '加拼音'))),
        h(Status, runner),
        out ? h('div', { className: 'bkt-section' },
          h('div', { className: 'bkt-result bkt-py' }, out.pinyin),
          h(Notes, { title: '请核对', items: out.polyphones, warn: true }),
          h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn', onClick: async () => {
            try { await window.navigator.clipboard.writeText(out.pinyin); setCopied(true) } catch (_e) { setCopied(false) }
          } }, copied ? '复制好了' : '复制'))) : null)
    }

    /**
     * “改卡片上的字”：卡上的汉字、拼音、英文就是本课词表里的词，
     * 在这里改了存进词表（别的成品用到这个词也会提示更新），再按原来的做法重排一版（旧版留着）。
     */
    function EditCards({ out, lesson, setLesson, onMade, report }) {
      const runner = useRunner()
      const [open, setOpen] = React.useState(false)
      const [rows, setRows] = React.useState({})
      const words = (lesson && lesson.words) || []
      const cards = (out.cards || []).filter(c => c.word_id && words.some(w => w.id === c.word_id))
      if (!out.material || !cards.length) return null
      const start = () => {
        const init = {}
        for (const c of cards) {
          const w = words.find(x => x.id === c.word_id)
          init[c.word_id] = { hanzi: w.hanzi, pinyin: w.pinyin, english: w.english || '' }
        }
        setRows(init)
        setOpen(true)
      }
      if (!open) return h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn', onClick: start }, '改卡片上的字'))
      const set = (id, field) => e => setRows(Object.assign({}, rows, { [id]: Object.assign({}, rows[id], { [field]: e.target.value }) }))
      const save = () => runner.run('正在改、重排……', async () => {
        let changed = 0
        for (const c of cards) {
          const w = words.find(x => x.id === c.word_id)
          const row = rows[c.word_id]
          const fields = {}
          for (const f of ['hanzi', 'pinyin', 'english']) if (row[f].trim() !== String(w[f] || '').trim() && row[f].trim()) fields[f] = row[f].trim()
          if (Object.keys(fields).length) { setLesson(await call('word_update', { id: c.word_id, fields })); changed += 1 }
        }
        const d = await call('cards', { base_id: out.material.id })
        onMade(d)
        setLesson(await call('lesson'))
        setOpen(false)
        report.tell((changed ? '改了 ' + changed + ' 个词，' : '') + '重排成第 ' + d.version + ' 版（旧版留着）。')
      })
      return h('div', { className: 'bkt-section bkt-edit', 'data-beike-edit': 'cards' },
        h('div', { className: 'bkt-label' }, '改卡片上的字'),
        h('div', { className: 'bkt-hint' }, '改的是本课词表里的这几个词：用到它们的练习、课件也会提示按新词表更新。'),
        h('table', { className: 'bkt-table' },
          h('thead', null, h('tr', null, ['第几张', '汉字', '拼音', '英文'].map((t, i) => h('th', { key: i }, t)))),
          h('tbody', null, cards.map(c => h('tr', { key: c.word_id },
            h('td', { className: 'bkt-lv' }, c.no),
            h('td', null, h('input', { className: 'bkt-in bkt-hz', value: rows[c.word_id].hanzi, 'aria-label': '第 ' + c.no + ' 张的汉字', onChange: set(c.word_id, 'hanzi') })),
            h('td', null, h('input', { className: 'bkt-in bkt-py', value: rows[c.word_id].pinyin, 'aria-label': '第 ' + c.no + ' 张的拼音', onChange: set(c.word_id, 'pinyin') })),
            h('td', null, h('input', { className: 'bkt-in', value: rows[c.word_id].english, placeholder: '英文', 'aria-label': '第 ' + c.no + ' 张的英文', onChange: set(c.word_id, 'english') })))))),
        h('div', { className: 'bkt-row' },
          h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: Boolean(runner.busy), onClick: save }, '存好并重排'),
          h('button', { type: 'button', className: 'bkt-btn', onClick: () => setOpen(false) }, '不改了')),
        h(Status, runner))
    }

    function CardsView({ lesson, setLesson }) {
      const runner = useRunner()
      const words = (lesson && lesson.words) || []
      const [skip, setSkip] = React.useState({})
      const [version, setVersion] = React.useState('讲解')
      const [layout, setLayout] = React.useState('一页三张')
      const [pictures, setPictures] = React.useState('配图')
      const [style, setStyle] = React.useState('卡通')
      const [title, setTitle] = React.useState('')
      const [out, setOut] = React.useState(null)
      if (!lesson) return h('div', { className: 'bkt-hint' }, '正在打开这节课……')
      if (!words.length) {
        return h('div', { className: 'bkt-hint' }, '词表还是空的。先去“本课词表”加几个词。',
          h('button', { type: 'button', className: 'bkt-link', onClick: () => ui.set({ view: 'words' }) }, '去本课词表 ›'))
      }
      const ids = words.filter(w => !skip[w.id]).map(w => w.id)
      const withPicture = words.filter(w => !skip[w.id] && w.picture).length
      return h(React.Fragment, null,
        h(Field, { label: '用哪些词（点一下去掉 / 选上）' },
          h('div', { className: 'bkt-chips' }, words.map(w => h('button', {
            key: w.id, type: 'button', className: 'bkt-chip' + (skip[w.id] ? '' : ' on'),
            onClick: () => setSkip(Object.assign({}, skip, { [w.id]: !skip[w.id] })) }, w.hanzi)))),
        h(Field, { label: '版本' }, h(Seg, { value: version, onChange: setVersion,
          items: [['讲解', '讲解版（全显示）'], ['认读', '认读版（藏拼音）'], ['回忆', '回忆版（藏汉字）']] })),
        h(Field, { label: '版式' }, h(Seg, { value: layout, onChange: setLayout, items: [['一页三张', '一页三张'], ['一页一张', '一页一张']] })),
        h(Field, { label: '插图', hint: pictures === '配图' ? (withPicture
          ? withPicture + ' 个词写了插图画什么，会画 ' + withPicture + ' 张（只画图、不画字，十几秒）。'
          : '选的词都没写“插图画什么”，这次不会配图；要配图先去“本课词表”里写上。') : null },
        h(Seg, { value: pictures, onChange: setPictures, items: [['配图', '配图'], ['不配图', '不配图']] }),
        pictures === '配图' ? h(Seg, { value: style, onChange: setStyle, items: [['卡通', '卡通'], ['照片', '照片'], ['简笔画', '简笔画']] }) : null),
        h(Field, { label: '标题' }, h('input', { className: 'bkt-in', value: title, placeholder: lesson.title || '不填就用前几个词',
          'aria-label': '词卡标题', onChange: e => setTitle(e.target.value) })),
        h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: !ids.length || Boolean(runner.busy),
          onClick: () => runner.run(pictures === '配图' && withPicture ? '正在做词卡，要画插图，十几秒……' : '正在做词卡……', async () => {
            setOut(await call('cards', { word_ids: ids, version, layout, style, no_pictures: pictures !== '配图', title: title.trim() }))
          }) }, '做词卡（' + ids.length + ' 张）')),
        h(Status, runner),
        out ? h('div', { className: 'bkt-section', 'data-beike-toolbox-result': 'cards' },
          h('div', { className: 'bkt-ok' }, '✓ ' + out.check),
          out.preview ? h(Shot, { src: out.preview, alt: '第 1 页' }) : null,
          h(Notes, { title: '请核对', items: out.to_check, warn: true }),
          h(Notes, { title: '插图没画成（位置留了虚线框）', items: out.missing_pictures, warn: true }),
          h('div', { className: 'bkt-row' },
            h(Download, { abs: out.pdf_abs, label: '下载 ' + out.name }),
            h(AskButton, { line: '接着改词卡「' + out.title + '（' + out.card_version + '版）」第 ' + out.version + ' 版：' })),
          h(EditCards, { key: out.job_id, out, lesson, setLesson, onMade: setOut, report: runner })) : null)
    }

    // 一行几格（A4 竖版、左右各留 18 毫米）：跟 scripts/copybook.py 算的一样
    const ROW_CELLS = { 大: 8, 中: 11, 小: 14 }
    function CopybookView({ lesson }) {
      const runner = useRunner()
      const picker = useCharPicker(lesson)
      const [grid, setGrid] = React.useState('米字格')
      const [size, setSize] = React.useState('中')
      const [trace, setTrace] = React.useState('3')
      const [partial, setPartial] = React.useState('2')
      const [strokes, setStrokes] = React.useState('yes')
      const [pinyin, setPinyin] = React.useState('yes')
      const [title, setTitle] = React.useState('')
      const [out, setOut] = React.useState(null)
      if (!lesson) return h('div', { className: 'bkt-hint' }, '正在打开这节课……')
      const cells = ROW_CELLS[size]
      const blank = cells - 1 - Number(trace) - Number(partial)
      const list = picker.list
      return h(React.Fragment, null,
        picker.view('字帖', c => c.hand ? c.hand + '手写' : '手写表里没有', '写'),
        h(Field, { label: '格子' }, h(Seg, { value: grid, onChange: setGrid, items: ['米字格', '田字格', '回宫格', '九宫格', '空白格'].map(x => [x, x]) })),
        h(Field, { label: '格子大小' }, h(Seg, { value: size, onChange: setSize, items: [['大', '大（20 毫米）'], ['中', '中（15 毫米）'], ['小', '小（12 毫米）']] })),
        h(Field, { label: '一行怎么排', hint: blank >= 0
          ? '一行 ' + cells + ' 格：示范 1 格 → 描红 ' + trace + ' 格 → 写到一半 ' + partial + ' 格（按笔顺给前几笔，学生接着写完）→ 自己写 ' + blank + ' 格'
          : '这个大小一行只有 ' + cells + ' 格，放不下：少几格描红或写到一半。' },
          h('div', { className: 'bkt-row' },
            h('span', { className: 'bkt-mini' }, '描红'), h(Seg, { value: trace, onChange: setTrace, items: ['0', '1', '2', '3', '4', '5'].map(n => [n, n]) }),
            h('span', { className: 'bkt-mini' }, '写到一半'), h(Seg, { value: partial, onChange: setPartial, items: ['0', '1', '2', '3'].map(n => [n, n]) }))),
        h(Field, { label: '笔顺、拼音' }, h('div', { className: 'bkt-row' },
          h(Seg, { value: strokes, onChange: setStrokes, items: [['yes', '每个字上面画笔顺'], ['no', '不画笔顺']] }),
          h(Seg, { value: pinyin, onChange: setPinyin, items: [['yes', '加拼音'], ['no', '不加拼音']] }))),
        h(Field, { label: '标题' }, h('input', { className: 'bkt-in', value: title, placeholder: lesson.title || '汉字书写练习',
          'aria-label': '字帖标题', onChange: e => setTitle(e.target.value) })),
        h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn bkt-main',
          disabled: !list.length || picker.lacking.length > 0 || blank < 0 || Boolean(runner.busy),
          onClick: () => runner.run('正在做字帖……', async () => {
            setOut(await call('copybook', { word_ids: picker.ids, text: picker.text, exclude: picker.drop, grid, size,
              trace: Number(trace), partial: Number(partial),
              strokes: strokes === 'yes', pinyin: pinyin === 'yes', title: title.trim() }))
          }) }, '做字帖（' + list.length + ' 个字）')),
        h(Status, runner),
        out ? h('div', { className: 'bkt-section', 'data-beike-toolbox-result': 'copybook' },
          h('div', { className: 'bkt-ok' }, '✓ ' + out.check),
          h('div', { className: 'bkt-hint' }, out.row + ' · 共 ' + out.pages + ' 页'),
          out.preview ? h(Shot, { src: out.preview, alt: '第 1 页' }) : null,
          h(Notes, { title: '请核对', items: out.to_check, warn: true }),
          out.hand_note ? h('div', { className: 'bkt-hint' }, out.hand_note) : null,
          h('div', { className: 'bkt-row' },
            h(Download, { abs: out.pdf_abs, label: '下载 ' + out.name }),
            h(AskButton, { line: '接着改字帖「' + out.title + '」第 ' + out.version + ' 版：' }))) : null)
    }

    /** 字帖、部首卡共用：从词表勾词拆成字（也能直接打字），点一下哪个字这次不要。 */
    function useCharPicker(lesson) {
      const words = (lesson && lesson.words) || []
      const [skip, setSkip] = React.useState({})
      const [text, setText] = React.useState('')
      const [drop, setDrop] = React.useState('')
      const [chars, setChars] = React.useState(null)
      const ids = words.filter(w => !skip[w.id]).map(w => w.id)
      const picked = ids.join(',') + '|' + text + '|' + drop
      React.useEffect(() => {
        if (!lesson) return undefined
        if (!ids.length && !text.trim()) { setChars({ chars: [], notes: [] }); return undefined }
        let alive = true
        const timer = setTimeout(() => {
          call('copybook_chars', { word_ids: ids, text, exclude: drop })
            .then(d => { if (alive) setChars(d) })
            .catch(e => { if (alive) setChars({ chars: [], notes: [], error: e.message }) })
        }, 400)
        return () => { alive = false; clearTimeout(timer) }
      }, [picked, Boolean(lesson)])
      const list = (chars && chars.chars) || []
      const lacking = (chars && chars.no_strokes) || []
      const view = (label, tag, verb) => h(React.Fragment, null,
        words.length ? h(Field, { label: '用本课词表里的哪些词（点一下去掉 / 选上），会拆成单字' },
          h('div', { className: 'bkt-chips' }, words.map(w => h('button', {
            key: w.id, type: 'button', className: 'bkt-chip' + (skip[w.id] ? '' : ' on'),
            onClick: () => setSkip(Object.assign({}, skip, { [w.id]: !skip[w.id] })) }, w.hanzi))))
          : h('div', { className: 'bkt-hint' }, '词表还是空的：可以直接在下面打字，或者先去“本课词表”加词。'),
        h(Field, { label: '也可以直接打字' }, h('input', { className: 'bkt-in', value: text, placeholder: '比如：你好谢谢',
          'aria-label': label + '要写的字', onChange: e => setText(e.target.value) })),
        list.length || drop ? h(Field, { label: '要' + verb + '的字（' + list.length + ' 个，同一个字只' + verb + '一次）',
          hint: '点一下哪个字，这次就不' + verb + '它（别的字照样用词里的读音）；再点一下放回来。' },
          h('div', { className: 'bkt-chips' },
            list.map(c => h('button', { key: c.char, type: 'button', className: 'bkt-chip on', title: '这次不' + verb + '“' + c.char + '”',
              onClick: () => setDrop(drop + c.char) }, h('span', null, c.char), h('small', null, c.pinyin + ' · ' + tag(c)))),
            Array.from(drop).map(c => h('button', { key: 'x' + c, type: 'button', className: 'bkt-chip bkt-off', title: '放回来',
              onClick: () => setDrop(drop.split(c).join('')) }, h('span', null, c), h('small', null, '不' + verb))))) : null,
        lacking.length ? h('div', { className: 'bkt-status bkt-err' }, '这几个字没有笔顺数据，画不了：' + lacking.join('、') + '。去掉它们再做。') : null,
        chars && chars.error ? h('div', { className: 'bkt-status bkt-err' }, chars.error) : null)
      return { ids, text, drop, list, lacking, view }
    }

    function RadicalView({ lesson }) {
      const runner = useRunner()
      const picker = useCharPicker(lesson)
      const [perPage, setPerPage] = React.useState('6')
      const [title, setTitle] = React.useState('')
      const [out, setOut] = React.useState(null)
      if (!lesson) return h('div', { className: 'bkt-hint' }, '正在打开这节课……')
      const singles = picker.list.filter(c => c.single).length
      const unmarked = picker.list.filter(c => c.unmarked).length
      return h(React.Fragment, null,
        picker.view('部首卡', c => c.single ? '独体字，不拆' : c.unmarked ? '没标部首，不拆' : '部首标颜色', '做'),
        h(Field, { label: '一页几张' }, h(Seg, { value: perPage, onChange: setPerPage, items: [['6', '6 张'], ['4', '4 张（大一点）']] })),
        h(Field, { label: '卡上有什么', hint: '部首的名字（单人旁、木字旁……）数据里没有，卡上留一条横线，老师或学生自己写。' },
          h('div', null, '大字上的部首一个颜色，旁边拆开画（你 = 亻 + 尔），下面写拼音和出自哪个词。' +
            (singles ? singles + ' 个独体字只画大字、不拆。' : '') +
            (unmarked ? unmarked + ' 个字笔顺数据里没标部首，只画大字、不拆，要拆请自己在卡上标。' : ''))),
        h(Field, { label: '标题' }, h('input', { className: 'bkt-in', value: title, placeholder: lesson.title || '部首卡',
          'aria-label': '部首卡标题', onChange: e => setTitle(e.target.value) })),
        h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn bkt-main',
          disabled: !picker.list.length || picker.lacking.length > 0 || Boolean(runner.busy),
          onClick: () => runner.run('正在做部首卡……', async () => {
            setOut(await call('radical', { word_ids: picker.ids, text: picker.text, exclude: picker.drop,
              per_page: Number(perPage), title: title.trim() }))
          }) }, '做部首卡（' + picker.list.length + ' 张）')),
        h(Status, runner),
        out ? h('div', { className: 'bkt-section', 'data-beike-toolbox-result': 'radical' },
          h('div', { className: 'bkt-ok' }, '✓ ' + out.check),
          h('div', { className: 'bkt-hint' }, out.note + ' 共 ' + out.pages + ' 页。'),
          out.preview ? h(Shot, { src: out.preview, alt: '第 1 页' }) : null,
          h(Notes, { title: '请核对', items: out.to_check, warn: true }),
          h('div', { className: 'bkt-row' },
            h(Download, { abs: out.pdf_abs, label: '下载 ' + out.name }),
            h(AskButton, { line: '接着改部首卡「' + out.title + '」第 ' + out.version + ' 版：' }))) : null)
    }

    const UNO_ACTIONS = [['skip', '跳过'], ['reverse', '反转'], ['draw2', '+2'], ['wild', '万能']]
    function UnoView({ lesson }) {
      const runner = useRunner()
      const words = (lesson && lesson.words) || []
      const [skip, setSkip] = React.useState(() => Object.fromEntries(words.slice(12).map(w => [w.id, true])))
      const [face, setFace] = React.useState('汉字＋拼音')
      const [off, setOff] = React.useState({})
      const [title, setTitle] = React.useState('')
      const [out, setOut] = React.useState(null)
      if (!lesson) return h('div', { className: 'bkt-hint' }, '正在打开这节课……')
      if (words.length < 3) {
        return h('div', { className: 'bkt-hint' }, '中文 UNO 至少要 3 个词，词表里现在有 ' + words.length + ' 个。',
          h('button', { type: 'button', className: 'bkt-link', onClick: () => ui.set({ view: 'words' }) }, '去本课词表 ›'))
      }
      const chosen = words.filter(w => !skip[w.id])
      const noEnglish = chosen.filter(w => !w.english).map(w => w.hanzi)
      const actions = UNO_ACTIONS.filter(([key]) => key !== 'wild' && !off[key]).length
      const wild = !off.wild
      const total = chosen.length * 4 + actions * 4 + (wild ? 4 : 0)
      const problem = chosen.length < 3 ? '至少选 3 个词' : chosen.length > 12 ? '一副最多 12 个词' : face === '英文' && noEnglish.length
        ? '这几个词还没写英文：' + noEnglish.join('、') + '（去“本课词表”写上，或者换别的牌面）' : ''
      return h(React.Fragment, null,
        h(Field, { label: '用哪些词（3–12 个，点一下去掉 / 选上）' },
          h('div', { className: 'bkt-chips' }, words.map(w => h('button', {
            key: w.id, type: 'button', className: 'bkt-chip' + (skip[w.id] ? '' : ' on'),
            onClick: () => setSkip(Object.assign({}, skip, { [w.id]: !skip[w.id] })) }, w.hanzi)))),
        h(Field, { label: '牌面' }, h(Seg, { value: face, onChange: setFace, items: ['汉字＋拼音', '只有汉字', '拼音', '英文'].map(x => [x, x]) })),
        h(Field, { label: '功能牌（点一下去掉 / 加上）' },
          h('div', { className: 'bkt-chips' }, UNO_ACTIONS.map(([key, label]) => h('button', {
            key, type: 'button', className: 'bkt-chip' + (off[key] ? '' : ' on'),
            onClick: () => setOff(Object.assign({}, off, { [key]: !off[key] })) }, label)))),
        h(Field, { label: '玩法', hint: '牌上印着颜色的名字，色弱的学生也分得清；最后一张是规则卡，最后一页是牌背（双面打印时用）。' },
          h('div', null, '同色或同一个词都能出，出牌要把词读出来。')),
        h('div', { className: 'bkt-hint' }, chosen.length + ' 个词 × 4 色 = ' + chosen.length * 4 + ' 张' +
          (actions ? '，功能牌 ' + actions * 4 + ' 张' : '') + (wild ? '，万能 4 张' : '') + '，共 ' + total + ' 张'),
        h(Field, { label: '标题' }, h('input', { className: 'bkt-in', value: title, placeholder: lesson.title || '不填就用前几个词',
          'aria-label': 'UNO 标题', onChange: e => setTitle(e.target.value) })),
        problem ? h('div', { className: 'bkt-status bkt-err' }, problem) : null,
        h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: Boolean(problem) || Boolean(runner.busy),
          onClick: () => runner.run('正在做 UNO 牌……', async () => {
            setOut(await call('uno', { word_ids: chosen.map(w => w.id), face, skip: !off.skip, reverse: !off.reverse,
              draw2: !off.draw2, wild, title: title.trim() }))
          }) }, '做 UNO 牌（' + total + ' 张）')),
        h(Status, runner),
        out ? h('div', { className: 'bkt-section', 'data-beike-toolbox-result': 'uno' },
          h('div', { className: 'bkt-ok' }, '✓ ' + out.check),
          h('div', { className: 'bkt-hint' }, out.deck + ' · 共 ' + out.pages + ' 页'),
          out.preview ? h(Shot, { src: out.preview, alt: '第 1 页' }) : null,
          h('div', { className: 'bkt-row' },
            h(Download, { abs: out.pdf_abs, label: '下载 ' + out.name }),
            h(AskButton, { line: '接着改中文 UNO「' + out.title + '」第 ' + out.version + ' 版：' }))) : null)
    }

    // 改题目的写法（和 scripts/exercises.py 开头说的一样）
    const ITEM_HINTS = {
      挖空: '一句一行，要挖的词用【】括起来，比如：A：你好，【苹果】多少钱一斤？',
      对话排序: '按正确的顺序一句一行，排版时程序打乱。',
      连词成句: '一题一行，按正确的顺序用 / 隔开，比如：我 / 想 / 买 / 两斤 / 苹果。逗号单独一块：你好 / ， / 我 / 要 / 苹果。',
      配对: '一对一行，比如：苹果 = apple',
    }
    /** “改题目”：每份练习都有一个文字版，一行一题；改好按改好的重排（还是学生版、教师版，还是读回核对）。 */
    function EditItems({ out, onMade, report }) {
      const runner = useRunner()
      const [open, setOpen] = React.useState(false)
      const [text, setText] = React.useState(out.items_text || '')
      if (!out.material || !out.items_text) return null
      if (!open) {
        return h('div', { className: 'bkt-row' },
          h('button', { type: 'button', className: 'bkt-btn', onClick: () => { setText(out.items_text); setOpen(true) } }, '改题目'))
      }
      const rows = Math.min(14, Math.max(4, text.split('\n').length + 1))
      return h('div', { className: 'bkt-section bkt-edit', 'data-beike-edit': 'exercise' },
        h(Field, { label: '改题目（' + out.mode + '，一行一题）', hint: ITEM_HINTS[out.mode] },
          h('textarea', { className: 'bkt-in bkt-area', rows, value: text, 'aria-label': '改题目', onChange: e => setText(e.target.value) })),
        h('div', { className: 'bkt-row' },
          h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: Boolean(runner.busy) || !text.trim(),
            onClick: () => runner.run('正在按改好的题目重排……', async () => {
              const d = await call('exercise', { base_id: out.material.id, items_text: text })
              onMade(d)
              setOpen(false)
              report.tell('按改好的题目重排成第 ' + d.version + ' 版（旧版留着）。')
            }) }, '按改好的重排'),
          h('button', { type: 'button', className: 'bkt-btn', onClick: () => setOpen(false) }, '不改了')),
        h(Status, runner))
    }

    function ExerciseView({ lesson }) {
      const runner = useRunner()
      const words = (lesson && lesson.words) || []
      const sources = (lesson && lesson.sources) || []
      const [text, setText] = React.useState(sources.length ? sources[sources.length - 1].text : '')
      const [type, setType] = React.useState('挖空')
      const [mode, setMode] = React.useState('对话排序')
      const [chosen, setChosen] = React.useState(null)
      const [bank, setBank] = React.useState(true)
      const [title, setTitle] = React.useState('')
      const [seed, setSeed] = React.useState(0)
      const [out, setOut] = React.useState(null)
      React.useEffect(() => { if (!text && sources.length) setText(sources[sources.length - 1].text) }, [sources.length])
      if (!lesson) return h('div', { className: 'bkt-hint' }, '正在打开这节课……')
      const usesTargets = type === '挖空' || type === '配对'
      const inText = words.filter(w => text.includes(w.hanzi)).map(w => w.id)
      const picked = chosen || (type === '配对' ? words.map(w => w.id) : inText)
      const make = nextSeed => runner.run('正在出题……', async () => {
        const args = { type, order_mode: mode, text, word_bank: bank, title: title.trim(), seed: nextSeed }
        if (usesTargets) args.target_ids = words.filter(w => picked.includes(w.id)).map(w => w.id)
        setSeed(nextSeed)
        setOut(await call('exercise', args))
      })
      return h(React.Fragment, null,
        type !== '配对' ? h(Field, { label: '材料（课文或对话，一句一行）' },
          h('textarea', { className: 'bkt-in bkt-area', rows: 5, value: text, placeholder: 'A：你好，苹果多少钱一斤？\nB：五块钱一斤。',
            'aria-label': '练习材料', onChange: e => { setText(e.target.value); setChosen(null) } })) : null,
        h(Field, { label: '题型' }, h(Seg, { value: type, onChange: (v) => { setType(v); setChosen(null) },
          items: [['挖空', '挖空'], ['排序', '排序'], ['配对', '配对']] })),
        type === '排序' ? h(Field, { label: '怎么排' }, h(Seg, { value: mode, onChange: setMode,
          items: [['对话排序', '对话排序'], ['连词成句', '连词成句']] })) : null,
        usesTargets ? h(Field, { label: type === '挖空' ? '挖哪几个词（来自本课词表）' : '配对用哪些词（来自本课词表）',
          hint: words.length ? null : '词表还是空的，先去“本课词表”加词。' },
        h('div', { className: 'bkt-chips' }, words.map(w => h('button', {
          key: w.id, type: 'button', className: 'bkt-chip' + (picked.includes(w.id) ? ' on' : ''),
          title: type === '挖空' && !text.includes(w.hanzi) ? '材料里没有这个词' : '',
          onClick: () => setChosen(picked.includes(w.id) ? picked.filter(i => i !== w.id) : picked.concat([w.id])) },
        w.hanzi, type === '挖空' && !text.includes(w.hanzi) ? h('small', null, '材料里没有') : null)))) : null,
        type === '挖空' ? h('label', { className: 'bkt-check' }, h('input', { type: 'checkbox', checked: bank, onChange: e => setBank(e.target.checked) }),
          ' 题目上面给出选词框') : null,
        h(Field, { label: '标题' }, h('input', { className: 'bkt-in', value: title, placeholder: lesson.title || type + '练习',
          'aria-label': '练习标题', onChange: e => setTitle(e.target.value) })),
        h('div', { className: 'bkt-row' }, h('button', { type: 'button', className: 'bkt-btn bkt-main', disabled: Boolean(runner.busy),
          onClick: () => make(0) }, '出题')),
        h(Status, runner),
        out ? h('div', { className: 'bkt-section', 'data-beike-toolbox-result': 'exercise' },
          h('div', { className: 'bkt-ok' }, '✓ ' + out.check),
          h(Notes, { title: '提醒', items: out.notes, warn: true }),
          out.previews && out.previews.student ? h('div', { className: 'bkt-pages' },
            h('figure', null, h(Shot, { src: out.previews.student, alt: '学生版第 1 页' }), h('figcaption', null, '学生版')),
            h('figure', null, h(Shot, { src: out.previews.teacher, alt: '教师版第 1 页' }), h('figcaption', null, '教师版（带答案）'))) : null,
          h('div', { className: 'bkt-row' },
            h(Download, { abs: out.student_abs, label: '下载学生版' }),
            h(Download, { abs: out.teacher_abs, label: '下载教师版' }),
            type !== '配对' || words.length > 2 ? h('button', { type: 'button', className: 'bkt-btn', onClick: () => (out.edited && out.material
              ? runner.run('正在出题……', async () => {   // 改过的题目：照着改好的换一种顺序，不按材料重新出
                setSeed(seed + 1)
                setOut(await call('exercise', { base_id: out.material.id, seed: seed + 1 }))
              })
              : make(seed + 1)) }, '换一种顺序') : null,
            h(AskButton, { line: '接着改练习「' + out.title + (out.title.includes(out.mode) ? '' : '（' + out.mode + '）') + '」第 ' + out.version + ' 版：' })),
          h(EditItems, { key: out.material ? out.material.id + '|' + out.version : out.version, out, onMade: setOut, report: runner })) : null)
    }

    function ToolboxPanel() {
      const s = React.useSyncExternalStore(ui.subscribe, ui.get, ui.get)
      const session = s.session && s.session.id ? String(s.session.id) : ''
      const [lesson, keepLesson] = React.useState(null)
      // 同时存几处（写完英文接着写下一个）时，回复可能先后颠倒：只认读得更晚的那份，旧的不盖掉新的；
      // 换了对话（可能是另一节课）以后，上一个对话来晚的回复也不认
      const setLesson = React.useCallback(next => keepLesson((prev) => {
        if (next && next.forSession !== undefined && next.forSession !== sessionOf()) return prev
        return (!next || !prev || !next.stamp || !prev.stamp || next.stamp >= prev.stamp) ? next : prev
      }), [])
      const [error, setError] = React.useState('')
      React.useEffect(() => { keepLesson(null); setError('') }, [session])
      React.useEffect(() => {
        if (!s.open) return undefined
        let alive = true
        call('lesson').then((d) => { if (alive) { setLesson(d); setError('') } }).catch((e) => { if (alive) setError(e.message) })
        const onKey = (e) => { if (e.key === 'Escape') ui.set({ open: false }) }
        window.addEventListener('keydown', onKey)
        return () => { alive = false; window.removeEventListener('keydown', onKey) }
      }, [s.open, s.view, session])
      if (!s.open) return null
      const tool = TOOLS.find(t => t.id === s.view)
      const props = { lesson, setLesson }
      const body = s.view === 'words' ? h(WordsView, props) : s.view === 'level' ? h(LevelView, props)
        : s.view === 'pinyin' ? h(PinyinView, props) : s.view === 'cards' ? h(CardsView, props)
          : s.view === 'exercise' ? h(ExerciseView, props) : s.view === 'copybook' ? h(CopybookView, props) : s.view === 'uno' ? h(UnoView, props) : s.view === 'radical' ? h(RadicalView, props) : h(HomeView, props)
      return h('div', { className: 'bkt-panel', role: 'dialog', 'aria-label': '小工具', 'data-beike-toolbox-panel': s.view },
        h('div', { className: 'bkt-head' },
          tool ? h('button', { type: 'button', className: 'bkt-back', onClick: () => ui.set({ view: 'home' }) }, '‹ 小工具') : null,
          h('b', null, tool ? tool.name : '小工具'),
          h('span', { className: 'bkt-lesson' }, lesson && lesson.title ? '这节课：' + lesson.title : ''),
          h('button', { type: 'button', className: 'bkt-close', 'aria-label': '关闭', onClick: () => ui.set({ open: false }) }, '×')),
        h('div', { className: 'bkt-body', key: session }, error ? h('div', { className: 'bkt-err' }, error) : body))
    }

    const CSS_TEXT = `
.bkt-home { margin: 2px 0 10px; }
.bkt-home-head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; margin: 0 2px 8px;
  font-size: 12.5px; color: var(--dsw-alias-label-tertiary); }
.bkt-home-head b { font-size: 14px; color: var(--dsw-alias-label-primary); }
.bkt-tiles { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.bkt-body .bkt-tiles { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.bkt-tile { display: flex; flex-direction: column; align-items: flex-start; gap: 1px; padding: 9px 11px; cursor: pointer; text-align: left; min-width: 0;
  border: 1px solid var(--dsw-alias-border-l2); border-radius: 12px; background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary); font: inherit; }
.bkt-tile:hover { border-color: var(--dsw-alias-state-business-primary); }
.bkt-mark { width: 24px; height: 24px; border-radius: 7px; display: flex; align-items: center; justify-content: center; margin-bottom: 4px;
  font-size: 13px; color: var(--dsw-alias-state-business-primary); background: color-mix(in srgb, var(--dsw-alias-state-business-primary) 12%, transparent); }
.bkt-name { font-weight: 600; font-size: 13.5px; }
.bkt-desc { font-size: 11.5px; color: var(--dsw-alias-label-tertiary); max-width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.bkt-mini { font-size: 12px; color: var(--dsw-alias-label-tertiary); }
.bkt-entry { border: 1px solid var(--dsw-alias-border-l2); background: transparent; border-radius: 8px; padding: 2px 10px; font: inherit;
  font-size: 12.5px; color: var(--dsw-alias-label-secondary); cursor: pointer; }
.bkt-entry:hover { color: var(--dsw-alias-state-business-primary); border-color: var(--dsw-alias-state-business-primary); }
.bkt-panel { position: fixed; top: 64px; right: 16px; bottom: 16px; z-index: 900; width: min(620px, calc(100vw - 32px));
  display: flex; flex-direction: column; background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary);
  border: 1px solid var(--dsw-alias-border-l2); border-radius: 14px; box-shadow: 0 12px 40px rgba(0, 0, 0, .18); overflow: hidden;
  font-size: 13.5px; line-height: 1.6; }
.bkt-head { display: flex; align-items: center; gap: 8px; padding: 12px 12px 10px 16px; border-bottom: 1px solid var(--dsw-alias-border-l3); }
.bkt-head b { font-size: 15px; }
.bkt-lesson { flex: 1; min-width: 0; font-size: 12.5px; color: var(--dsw-alias-label-tertiary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bkt-back { border: 0; background: none; padding: 2px 6px; border-radius: 6px; font: inherit; font-size: 13px; cursor: pointer; color: var(--dsw-alias-state-business-primary); }
.bkt-close { flex: none; width: 28px; height: 28px; border: 0; border-radius: 8px; background: transparent; cursor: pointer; font-size: 20px;
  line-height: 28px; color: var(--dsw-alias-label-secondary); }
.bkt-close:hover, .bkt-back:hover { background: var(--dsw-alias-interactive-bg-hover); }
.bkt-body { flex: 1; overflow: auto; padding: 12px 16px 18px; display: flex; flex-direction: column; gap: 10px; }
.bkt-field { display: flex; flex-direction: column; gap: 5px; }
.bkt-label { font-size: 12.5px; font-weight: 600; color: var(--dsw-alias-label-secondary); }
.bkt-hint { font-size: 12px; color: var(--dsw-alias-label-tertiary); }
.bkt-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.bkt-in { flex: 1; min-width: 0; box-sizing: border-box; border: 1px solid var(--dsw-alias-border-l2); border-radius: 8px; padding: 5px 8px;
  font: inherit; color: inherit; background: var(--dsw-alias-bg-base); }
.bkt-area { width: 100%; resize: vertical; }
.bkt-btn { border: 1px solid var(--dsw-alias-border-l2); border-radius: 8px; padding: 4px 12px; font: inherit; font-size: 13px; cursor: pointer;
  background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary); white-space: nowrap; }
.bkt-btn:hover { border-color: var(--dsw-alias-state-business-primary); }
.bkt-btn:disabled { opacity: .5; cursor: default; }
.bkt-main { border-color: transparent; color: #fff; background: var(--dsw-alias-state-business-primary); font-weight: 600; }
.bkt-link { border: 0; background: none; padding: 0 4px; font: inherit; font-size: 12.5px; cursor: pointer; color: var(--dsw-alias-state-business-primary); }
.bkt-x { border: 0; background: none; font-size: 16px; line-height: 1; cursor: pointer; color: var(--dsw-alias-label-tertiary); }
.bkt-seg { display: inline-flex; flex-wrap: wrap; gap: 4px; }
.bkt-seg button { border: 1px solid var(--dsw-alias-border-l2); border-radius: 8px; background: transparent; padding: 3px 10px; font: inherit;
  font-size: 12.5px; cursor: pointer; color: var(--dsw-alias-label-secondary); }
.bkt-seg button.on { border-color: var(--dsw-alias-state-business-primary); color: var(--dsw-alias-state-business-primary);
  background: color-mix(in srgb, var(--dsw-alias-state-business-primary) 8%, transparent); font-weight: 600; }
.bkt-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.bkt-chip { display: inline-flex; align-items: baseline; gap: 4px; border: 1px solid var(--dsw-alias-border-l2); border-radius: 14px; padding: 2px 10px;
  background: transparent; font: inherit; cursor: pointer; color: var(--dsw-alias-label-primary); }
.bkt-chip small { font-size: 11px; color: var(--dsw-alias-label-tertiary); }
.bkt-chip.on { border-color: var(--dsw-alias-state-business-primary); background: color-mix(in srgb, var(--dsw-alias-state-business-primary) 10%, transparent); }
.bkt-chip.done { opacity: .55; cursor: default; }
.bkt-chip.bkt-static { cursor: default; }
.bkt-chip.bkt-off { opacity: .55; text-decoration: line-through; }
.bkt-check { font-size: 12.5px; color: var(--dsw-alias-label-secondary); }
.bkt-section { display: flex; flex-direction: column; gap: 6px; }
.bkt-edit { padding: 10px 12px; border: 1px dashed var(--dsw-alias-border-l2); border-radius: 10px; }
.bkt-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.bkt-table th { text-align: left; font-weight: 600; font-size: 12px; color: var(--dsw-alias-label-tertiary); padding: 4px 4px; white-space: nowrap; }
.bkt-table td { border-top: 1px solid var(--dsw-alias-border-l3); padding: 5px 4px; vertical-align: top; }
.bkt-hz { font-size: 16px; white-space: nowrap; font-family: "Kaiti SC", "STKaiti", "KaiTi", serif; }
.bkt-py { font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif; }
.bkt-lv { white-space: nowrap; font-size: 12px; }
.bkt-src { font-size: 11.5px; color: var(--dsw-alias-label-tertiary); }
.bkt-sure { color: var(--dsw-alias-state-success-primary); }
.bkt-warn { color: var(--dsw-alias-state-warning-primary, #a15c00); }
.bkt-notes { font-size: 12.5px; }
.bkt-notes ul { margin: 2px 0 0; padding-left: 18px; }
.bkt-result { font-size: 18px; }
.bkt-status { min-height: 20px; }
.bkt-busy { font-size: 12.5px; color: var(--dsw-alias-state-business-primary); }
.bkt-ok { font-size: 12.5px; color: var(--dsw-alias-state-success-primary); }
.bkt-err { font-size: 12.5px; color: var(--dsw-alias-state-error-primary); }
.bkt-dl { font-size: 13px; color: var(--dsw-alias-state-business-primary); text-decoration: none; white-space: nowrap; }
.bkt-dl:hover { text-decoration: underline; }
.bkt-list { margin: 0; padding-left: 18px; }
.bkt-list li { display: flex; flex-wrap: wrap; gap: 8px; align-items: baseline; }
.bkt-page { width: 100%; max-width: 280px; border: 1px solid var(--dsw-alias-border-l2); border-radius: 6px; background: #fff; }
.bkt-pages { display: flex; gap: 10px; }
.bkt-shot { border: 0; padding: 0; background: none; cursor: zoom-in; display: block; width: 100%; max-width: 280px; }
.bkt-shot .bkt-page { display: block; }
.bkt-zoom { position: fixed; inset: 0; z-index: 950; background: rgba(0, 0, 0, .6); display: flex; flex-direction: column;
  align-items: center; justify-content: center; gap: 8px; cursor: zoom-out; }
.bkt-zoom img { max-width: min(760px, 92vw); max-height: 86vh; background: #fff; border-radius: 6px; box-shadow: 0 10px 40px rgba(0, 0, 0, .3); }
.bkt-zoom-tip { color: #fff; font-size: 12.5px; }
.bkt-pages figure { margin: 0; flex: 1; min-width: 0; }
.bkt-pages figcaption { font-size: 12px; color: var(--dsw-alias-label-tertiary); text-align: center; }
`

    return {
      inject: ['slots', 'remote', 'remote.agentPresets'],
      apply(ctx) {
        remote = ctx.remote
        ctx.effect(() => {
          const el = document.createElement('style')
          el.setAttribute('data-beike-toolbox-style', '')
          el.textContent = CSS_TEXT
          document.head.appendChild(el)
          return () => { el.remove() }
        }, 'beike-toolbox: styles')
        // 新会话页：输入框上方一块小工具格子（排在课件标签后面）
        ctx.slots.inject('conversation.input.dock', () => ctx.slots.register({
          name: 'conversation.input.dock', id: 'beike-toolbox-home', order: 7,
        }, ToolboxHome))
        // 对话进行中：输入框里左边一个“小工具”按钮
        ctx.slots.inject('conversation.input.left', () => ctx.slots.register({
          name: 'conversation.input.left', id: 'beike-toolbox-entry',
        }, ToolboxEntry))
        ctx.slots.inject('shell.overlay', () => ctx.slots.register({ name: 'shell.overlay', id: 'beike-toolbox-panel' }, ToolboxPanel))
        if (window.__BEIKE_TOOLBOX_TEST__) Object.assign(window.__BEIKE_TOOLBOX_TEST__, { ToolboxHome, ToolboxEntry, ToolboxPanel, ui })   // 只在测试里挂
      },
    }
  },
})
