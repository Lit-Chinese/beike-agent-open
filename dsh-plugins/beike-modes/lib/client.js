/*
 * 模式两级选择 · 浏览器这一半。第一级：简单任务模式 / 复杂任务模式；
 * 第二级：复杂任务模式下的教案、PPT、游戏。
 *
 * 放在新会话页原来模式选择框的位置：dsh 允许插件用更靠前的优先级替换这个位置（官方支持，不改 dsh 源码）。
 * 选了哪个：眼前这个还没开始的会话立刻换成它；这台浏览器记住它，下次新建会话自动换成它。
 * 不写 dsh 的“默认模式”设置：部署配置里已经定了默认（教案），dsh 不许网页再改它
 * （去改会报错“Configuration for agent-preset-registry is overridden by a home patch”）。
 * 对话开始以后就不能换模式了（dsh 的规定），所以这个选择只在新会话页出现。
 * 不做自动转交、不猜学生要做什么：简单还是复杂，由学生自己选。
 */
window.__ModuleLoader__.load({
  id: '@beike/dsh-client-ui-beike-modes',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const SIMPLE = { id: 'beike-simple', hint: '一句话能办的事：查资料、查等级、生成图片或朗读、标拼音、翻译改写。' }
    const COMPLEX = [
      { id: 'beike-lesson', label: '教案', hint: '和智能体一起写教案。它边想边写，每一步怎么想的会按时间出现在对话里。' },
      { id: 'beike-ppt', label: 'PPT', hint: '按教案做课件：先拟大纲，你确认后一页一页做，能配图、配朗读。' },
      { id: 'beike-game', label: '游戏', hint: '按教案设计课堂游戏，不用超纲词。' },
    ]
    const LAST_COMPLEX = 'beike-modes:last-complex'   // 点“复杂任务”时回到上次选的那一个
    const LAST_MODE = 'beike-modes:last'               // 下次新建会话自动换成它
    const KNOWN = [SIMPLE.id].concat(COMPLEX.map(c => c.id))
    const store = {
      get(key) { try { return window.localStorage.getItem(key) } catch (_e) { return null } },
      set(key, value) { try { window.localStorage.setItem(key, value) } catch (_e) { /* 记不住就算了 */ } },
    }
    const recall = () => {
      const id = store.get(LAST_COMPLEX)
      return COMPLEX.some(c => c.id === id) ? id : COMPLEX[0].id
    }
    const lastMode = () => { const id = store.get(LAST_MODE); return KNOWN.includes(id) ? id : '' }
    let remote = null

    function ModePicker(props) {
      const { sessionId } = props
      // 眼前这个会话：还没开始（blank）才能换模式；它现在是哪个模式
      const seat = typeof props.useSessions === 'function'
        ? props.useSessions((state) => {
          const one = state && state.byId && sessionId !== undefined ? state.byId[sessionId] : undefined
          if (!one) return ''
          return (one.blank ? 'blank|' : 'started|') + ((one.projectionValues && one.projectionValues.agentPreset) || '')
        })
        : ''
      const blank = seat.startsWith('blank|')
      const sessionPreset = seat.split('|')[1] || ''
      const [fallback, setFallback] = React.useState('')
      const [picked, setPicked] = React.useState('')
      const [busy, setBusy] = React.useState(false)
      const [error, setError] = React.useState('')
      React.useEffect(() => {   // 还没有会话时，显示部署定的默认模式
        let alive = true
        if (remote && remote.agentPresets) {
          Promise.resolve(remote.agentPresets.list()).then((r) => {
            if (!alive || !r || !r.ok) return
            const presets = (r.value && r.value.presets) || []
            const chosen = presets.find(p => p.isDefault) || presets[0]
            setFallback(chosen ? chosen.id : '')
          }).catch(() => {})
        }
        return () => { alive = false }
      }, [])
      React.useEffect(() => { setPicked('') }, [sessionId])
      const switchTo = async (id) => {   // 只换眼前还没开始的会话；开始了就不去碰它
        if (sessionId === undefined || !blank) return true
        const switched = await remote.agentPresets.select(sessionId, id)
        return !(switched && switched.ok === false)
      }
      React.useEffect(() => {   // 新建的空会话：换成这台浏览器上次选的模式
        const want = lastMode()
        if (!want || !blank || sessionId === undefined || !sessionPreset || want === sessionPreset) return
        Promise.resolve(switchTo(want)).catch(() => {})
      }, [sessionId, blank, sessionPreset])
      const current = picked || sessionPreset || fallback
      const isSimple = current === SIMPLE.id
      const choose = async (id) => {
        if (busy || !id || id === current) return
        setPicked(id)
        setError('')
        setBusy(true)
        store.set(LAST_MODE, id)
        if (id !== SIMPLE.id) store.set(LAST_COMPLEX, id)
        try {
          if (!await switchTo(id)) setError('这个会话已经开始了，换不了模式；新建一个会话再选。')
        } catch (_e) {
          setError('没连上服务器，请再点一次。')
        } finally {
          setBusy(false)
        }
      }
      const detail = isSimple ? SIMPLE : COMPLEX.find(c => c.id === current)
      return h('div', { className: 'bkm', 'data-beike-modes': current },
        h('div', { className: 'bkm-row' },
          h('div', { className: 'bkm-seg', role: 'radiogroup', 'aria-label': '任务类型' },
            h('button', { type: 'button', role: 'radio', 'aria-checked': isSimple, className: isSimple ? 'on' : '',
              disabled: busy, onClick: () => choose(SIMPLE.id) }, '简单任务'),
            h('button', { type: 'button', role: 'radio', 'aria-checked': !isSimple && Boolean(current), className: !isSimple && current ? 'on' : '',
              disabled: busy, onClick: () => choose(isSimple || !current ? recall() : current) }, '复杂任务')),
          !isSimple && current ? h(React.Fragment, null,
            h('span', { className: 'bkm-arrow', 'aria-hidden': true }, '›'),
            h('div', { className: 'bkm-seg bkm-sub', role: 'radiogroup', 'aria-label': '复杂任务做什么' },
              COMPLEX.map(c => h('button', { key: c.id, type: 'button', role: 'radio', 'aria-checked': current === c.id,
                className: current === c.id ? 'on' : '', disabled: busy, onClick: () => choose(c.id) }, c.label)))) : null),
        detail ? h('div', { className: 'bkm-hint' }, detail.hint) : null,
        error ? h('div', { className: 'bkm-err' }, error) : null)
    }

    const CSS_TEXT = `
.bkm { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.bkm-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.bkm-seg { display: inline-flex; padding: 2px; gap: 2px; border-radius: 10px; background: var(--dsw-alias-bg-secondary, rgba(0, 0, 0, .05)); }
.bkm-seg button { border: 0; background: transparent; padding: 4px 12px; border-radius: 8px; font: inherit; font-size: 13.5px;
  color: var(--dsw-alias-label-secondary); cursor: pointer; white-space: nowrap; }
.bkm-seg button.on { background: var(--dsw-alias-bg-base, #fff); color: var(--dsw-alias-label-primary); font-weight: 600;
  box-shadow: 0 1px 3px rgba(0, 0, 0, .12); }
.bkm-seg button:disabled { cursor: default; }
.bkm-sub button.on { color: var(--dsw-alias-state-business-primary); }
.bkm-arrow { color: var(--dsw-alias-label-tertiary); font-size: 16px; }
.bkm-hint { font-size: 12.5px; color: var(--dsw-alias-label-tertiary); padding-left: 4px; }
.bkm-err { font-size: 12.5px; color: var(--dsw-alias-state-error-primary); padding-left: 4px; }
`

    return {
      inject: ['slots', 'remote', 'remote.agentPresets'],
      apply(ctx) {
        remote = ctx.remote
        ctx.effect(() => {
          const el = document.createElement('style')
          el.setAttribute('data-beike-modes', '')
          el.textContent = CSS_TEXT
          document.head.appendChild(el)
          return () => { el.remove() }
        }, 'beike-modes: styles')
        // 优先级比 dsh 自带的选择框（0）靠前，就由这里来画这个位置
        ctx.slots.inject('conversation.hero.agentPreset', () => ctx.slots.register({
          name: 'conversation.hero.agentPreset', priority: -1,
        }, ModePicker))
        if (window.__BEIKE_MODES_TEST__) window.__BEIKE_MODES_TEST__.ModePicker = ModePicker   // 只在测试里挂
      },
    }
  },
})
