// 容器里的端口转发：dsh 出于安全只肯监听 127.0.0.1（它不许把“能执行命令”的服务直接开到网络上），
// 容器外的 Docker 端口映射又够不到容器的 127.0.0.1。这里在容器的 3091 口收请求，原样转给 127.0.0.1:3090。
// docker-compose.yml 只把 3091 映射到服务器本机的 127.0.0.1:8095，公网连不到，效果和 SSH 隧道一样。
//
//   node forward.mjs <监听端口> <目标端口>
import net from 'node:net'

const [listenPort, targetPort] = process.argv.slice(2).map(Number)
if (!listenPort || !targetPort) throw new Error('用法：node forward.mjs <监听端口> <目标端口>')

net.createServer(client => {
  const upstream = net.connect(targetPort, '127.0.0.1')
  client.pipe(upstream)
  upstream.pipe(client)
  client.on('error', () => upstream.destroy())
  upstream.on('error', () => client.destroy())
}).listen(listenPort, '0.0.0.0', () => console.log(`forward: 0.0.0.0:${listenPort} -> 127.0.0.1:${targetPort}`))
