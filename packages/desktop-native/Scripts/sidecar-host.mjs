import { EventEmitter } from "node:events"
import { createInterface } from "node:readline"

// Translate a private stdio control channel to Electron's utility-process contract.
// The packaged sidecar itself owns the HTTP service, auth, and provider transport.
const channel = new EventEmitter()
process.parentPort = channel
channel.postMessage = (message) => process.stdout.write(`aethyros-sidecar ${JSON.stringify(message)}\n`)
await import("./out/main/sidecar.js")
const input = createInterface({ input: process.stdin, crlfDelay: Infinity })
let stopping = false
const send = (data) => {
  if (stopping) return
  stopping = data?.type === "stop"
  channel.emit("message", { data })
}
input.on("line", (line) => {
  let data
  try {
    data = JSON.parse(line)
  } catch {
    return
  }
  send(data)
})
input.on("close", () => send({ type: "stop" }))
