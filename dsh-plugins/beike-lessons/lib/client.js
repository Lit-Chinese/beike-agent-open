/*
 * 我的备课 · 浏览器这一半（每课一个课程包、侧边栏“我的备课”列表）。
 *
 * dsh 的侧边栏本来就按“工作区”分组列对话，一节课就是一个工作区（服务器那一半见 index.js、lessons.js）。这里做两件事：
 *   - “添加工作区”换成“新建一节课”：dsh 在侧边栏和新会话页留了两个“挑文件夹”的位置（directoryFlow），
 *     原来放的是浏览服务器文件夹的窗口；现在放一个只填课名的小框，文件夹由服务器建在这位老师自己的备课目录下。
 *     拿掉过的课也在这里找回来。
 *   - 侧边栏、新会话页上“工作区”的字样换成“我的备课”“这节课”（只换中文）。
 * 不改 dsh 源码。
 */
window.__ModuleLoader__.load({
  id: '@beike/dsh-client-ui-beike-lessons',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const api = path => new URL(path, document.baseURI).href

    async function call(action, args) {
      let res
      try {
        res = await fetch(api('api/beike.lessons'), {
          method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' },
          body: JSON.stringify(Object.assign({ action }, args || {})),
        })
      } catch (_e) {
        throw new Error('没连上服务器，请再试一次。')
      }
      let data = null
      try { data = await res.json() } catch (_e) { /* 下面统一报错 */ }
      if (!data) throw new Error('服务器没回话，请再试一次。')
      if (!data.ok) throw new Error(data.error || '没建成，请再试一次。')
      return data
    }

    /** dsh 挑文件夹的位置上放的“新建一节课”：填课名，服务器建好文件夹交回路径（onPicked），dsh 接着登记、打开。 */
    function NewLessonFlow(props) {
      const { open, busy, onPicked, onCancel } = props
      const [title, setTitle] = React.useState('')
      const [error, setError] = React.useState('')
      const [working, setWorking] = React.useState(false)
      const [removed, setRemoved] = React.useState([])
      React.useEffect(() => {
        if (!open) return undefined
        setTitle(''); setError(''); setWorking(false); setRemoved([])
        let alive = true
        call('list').then((d) => { if (alive) setRemoved(d.removed || []) }).catch(() => {})
        const onKey = (e) => { if (e.key === 'Escape') onCancel() }
        window.addEventListener('keydown', onKey)
        return () => { alive = false; window.removeEventListener('keydown', onKey) }
      }, [open])
      if (!open) return null
      const go = async (action, args) => {
        setWorking(true)
        setError('')
        try {
          const d = await call(action, args)
          onPicked(d.path)
        } catch (e) {
          setError(e.message)
          setWorking(false)
        }
      }
      const create = () => {
        if (!title.trim()) { setError('给这节课起个名字，比如“第 3 课 买水果”。'); return }
        go('create', { title })
      }
      const disabled = working || busy
      return h('div', { className: 'bkl-mask', onMouseDown: (e) => { if (e.target === e.currentTarget && !disabled) onCancel() } },
        h('div', { className: 'bkl-dialog', role: 'dialog', 'aria-modal': true, 'aria-label': '新建一节课', 'data-beike-new-lesson': '' },
          h('div', { className: 'bkl-title' }, '新建一节课'),
          h('div', { className: 'bkl-hint' }, '每节课一个课包：这节课的词表、做好的词卡练习、教案和课件都放在一起，不会和别的课混在一起。'),
          h('input', { className: 'bkl-in', value: title, autoFocus: true, maxLength: 30, placeholder: '课名，比如：第 3 课 买水果',
            'aria-label': '课名', disabled,
            onChange: e => setTitle(e.target.value), onKeyDown: (e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); create() } } }),
          error ? h('div', { className: 'bkl-err', role: 'alert' }, error) : null,
          h('div', { className: 'bkl-row' },
            h('button', { type: 'button', className: 'bkl-btn', disabled, onClick: onCancel }, '取消'),
            h('button', { type: 'button', className: 'bkl-btn bkl-main', disabled, onClick: create }, working ? '正在建……' : '新建')),
          removed.length ? h('div', { className: 'bkl-back' },
            h('div', { className: 'bkl-hint' }, '拿掉过的课（点一下放回“我的备课”）'),
            h('div', { className: 'bkl-chips' }, removed.map(r => h('button', {
              key: r.id, type: 'button', className: 'bkl-chip', disabled, title: '放回来：' + r.title,
              onClick: () => go('restore', { id: r.id }) }, r.title)))) : null))
    }

    // dsh 侧边栏、新会话页上“工作区”的说法换成备课的说法（只换中文；英文界面照旧）
    const WORDS = {
      'section.workspaces': '我的备课',
      'workspace.add': '新建一节课',
      'menu.addWorkspace': '新建一节课…',
      'rename.workspace.title': '给这节课改名',
      'field.workspaceName': '课名',
      'delete.workspace': '从“我的备课”里拿掉',
      'delete.desc': '“{name}”会从“我的备课”里拿掉。课包、做好的材料和对话记录都还在，以后在“新建一节课”里能找回来。',
      'delete.pending': '正在拿掉……',
      'conflict.named': '已经有一节课叫“{name}”了。',
      'groupBy.workspace': '按课分组',
      'groupBy.workspaceTree': '按课分组（树）',
      'actions.workspace.aria': '“{name}”这节课的操作',
      'actions.newSession.aria': '在“{name}”里新建对话',
      'picker.loading': '正在打开我的备课…',
      'shortcut.directoryBusy': '正在新建一节课',
      'defaultWorkspace.failed': '没能打开默认的那节课，请在“我的备课”里新建一节课',
      'folderError.title': '没能打开这节课',
      'folderError.retry': '再试一次',
    }
    const fill = (text, params) => text.replace(/\{(\w+)\}/g, (all, key) => (params && params[key] !== undefined ? String(params[key]) : all))

    /** 在 dsh 的翻译函数前面垫一层：workspace 这一组的几句中文换掉，别的照旧。dsh 改了内部写法就什么也不做。 */
    function relabel(locale) {
      const original = locale && locale.translate
      if (typeof original !== 'function' || original.beikeLessons) return () => {}
      const patched = function (ns, key, params) {
        const active = String((this && this.snapshot && this.snapshot.active) || '').toLowerCase()
        if (ns === 'workspace' && active.startsWith('zh') && Object.prototype.hasOwnProperty.call(WORDS, key)) return fill(WORDS[key], params)
        return original.call(this, ns, key, params)
      }
      patched.beikeLessons = true
      locale.translate = patched
      return () => { if (locale.translate === patched) locale.translate = original }
    }

    const CSS_TEXT = `
.bkl-mask { position: fixed; inset: 0; z-index: 1000; background: rgba(0, 0, 0, .28); display: flex; align-items: flex-start; justify-content: center; padding-top: 14vh; }
.bkl-dialog { width: min(420px, calc(100vw - 32px)); display: flex; flex-direction: column; gap: 10px; padding: 18px 18px 16px; border-radius: 14px;
  background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary); border: 1px solid var(--dsw-alias-border-l2);
  box-shadow: 0 12px 40px rgba(0, 0, 0, .2); font-size: 13.5px; line-height: 1.6; }
.bkl-title { font-size: 16px; font-weight: 600; }
.bkl-hint { font-size: 12.5px; color: var(--dsw-alias-label-tertiary); }
.bkl-in { box-sizing: border-box; width: 100%; border: 1px solid var(--dsw-alias-border-l2); border-radius: 8px; padding: 7px 10px;
  font: inherit; font-size: 14px; color: inherit; background: var(--dsw-alias-bg-base); }
.bkl-in:focus { outline: none; border-color: var(--dsw-alias-state-business-primary); }
.bkl-err { font-size: 12.5px; color: var(--dsw-alias-state-error-primary); }
.bkl-row { display: flex; justify-content: flex-end; gap: 8px; }
.bkl-btn { border: 1px solid var(--dsw-alias-border-l2); border-radius: 8px; padding: 5px 16px; font: inherit; font-size: 13px; cursor: pointer;
  background: var(--dsw-alias-bg-base); color: var(--dsw-alias-label-primary); }
.bkl-btn:disabled { opacity: .55; cursor: default; }
.bkl-main { border-color: transparent; color: #fff; background: var(--dsw-alias-state-business-primary); font-weight: 600; }
.bkl-back { display: flex; flex-direction: column; gap: 6px; padding-top: 8px; border-top: 1px solid var(--dsw-alias-border-l3); }
.bkl-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.bkl-chip { border: 1px solid var(--dsw-alias-border-l2); border-radius: 14px; padding: 2px 10px; background: transparent; font: inherit; font-size: 12.5px;
  cursor: pointer; color: var(--dsw-alias-label-secondary); }
.bkl-chip:hover { border-color: var(--dsw-alias-state-business-primary); color: var(--dsw-alias-state-business-primary); }
`

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => {
          const el = document.createElement('style')
          el.setAttribute('data-beike-lessons-style', '')
          el.textContent = CSS_TEXT
          document.head.appendChild(el)
          return () => { el.remove() }
        }, 'beike-lessons: styles')
        ctx.effect(() => {
          const undo = relabel(ctx.locale)
          // 登记一组自己的字：dsh 借这一下让已经画出来的字重新取一遍（换上上面那几句）
          const drop = ctx.locale.register('beike-lessons', { zh: { 'lesson.new': '新建一节课' }, en: { 'lesson.new': 'New lesson' } })
          return () => { drop(); undo() }
        }, 'beike-lessons: 我的备课的说法')
        // 侧边栏的“+”、新会话页选课菜单里的“新建一节课…”都打开同一个小框
        ctx.slots.inject('conversation.hero.workspace.directoryFlow', () =>
          ctx.slots.inject('sidebar.workspaces.directoryFlow', function* () {
            yield ctx.slots.register({ name: 'conversation.hero.workspace.directoryFlow' }, NewLessonFlow)
            yield ctx.slots.register({ name: 'sidebar.workspaces.directoryFlow' }, NewLessonFlow)
          }))
        if (window.__BEIKE_LESSONS_TEST__) Object.assign(window.__BEIKE_LESSONS_TEST__, { NewLessonFlow, relabel, WORDS })   // 只在测试里挂
      },
    }
  },
})
