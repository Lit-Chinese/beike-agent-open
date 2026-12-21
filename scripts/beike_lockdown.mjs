// 自己注册的账号用的收紧配置。启动器 run_beike_web.mjs 在 BEIKE_LOCKDOWN=1 时用，另一半在 config/dsh-beike-lockdown.patch.yml。

/** 收紧配置下模式里去掉的工具：命令行、后台任务、技能（技能要靠命令行跑）。 */
export const LOCKED_TOOLS = ['tool-bash', 'tool-jobs', 'skill-filesystem', 'tool-skill']

/**
 * 从配置里删掉这几个插件（模式里 plugins 下的一项：“- id: xxx”那一行和它下面缩进更深的几行）。
 * 只按缩进认，不解析 YAML（!!js 段原样留着）。
 */
export function withoutPlugins(text, ids) {
  const lines = text.split('\n')
  const out = []
  for (let i = 0; i < lines.length; i++) {
    const m = lines[i].match(/^(\s*)- id: (\S+)\s*$/)
    if (m && ids.includes(m[2])) {
      const indent = m[1].length
      while (i + 1 < lines.length && (lines[i + 1].trim() === '' ? false : lines[i + 1].match(/^\s*/)[0].length > indent)) i++
      continue
    }
    out.push(lines[i])
  }
  return out.join('\n')
}

