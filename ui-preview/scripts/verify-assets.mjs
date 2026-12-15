import {mkdtemp, readFile, readdir, rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {build} from 'vite'

// Build outside web/ so a stale or missing checked-in asset fails instead of being repaired.
async function files(root) {
  const result = new Map()
  for (const path of await readdir(root, {recursive: true, withFileTypes: true})) {
    if (path.isDirectory()) continue
    if (!path.isFile()) throw new Error('预览产物包含非普通文件 ' + path.name)
    const file = join(path.parentPath, path.name)
    result.set(file.slice(root.length + 1), await readFile(file))
  }
  return result
}

const outDir = await mkdtemp(join(tmpdir(), 'hexu-preview-'))
try {
  await build({build: {outDir, emptyOutDir: false}, logLevel: 'warn'})
  const built = await files(outDir)
  const checked = await files(join(process.cwd(), 'web'))
  const mismatched = [...new Set([...built.keys(), ...checked.keys()])]
    .filter(name => !checked.has(name) || !built.get(name)?.equals(checked.get(name)))
  if (mismatched.length) {
    throw new Error('预览产物与当前源码不一致，请先执行 npm run build 并提交 web 目录变更\n' + mismatched.join('\n'))
  }
  for (const [name, content] of built) {
    if (/示例数据|模拟岗位|山野自营旗舰店|晚樱修护精华液|HX-2604|演练数据/.test(content.toString())) {
      throw new Error('正式构建混入演练内容 ' + name)
    }
  }
  console.log('正式产物已逐字节核对，共 ' + checked.size + ' 个文件。')
} finally {
  await rm(outDir, {recursive: true, force: true})
}
