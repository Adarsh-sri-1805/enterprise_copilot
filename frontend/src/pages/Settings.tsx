import { useState } from 'react'
import { api } from '../api'
import { useAction } from '../hooks'
import { Button, Card, Field, Heading, Modal, State } from '../components/ui'
import type { SettingsData } from '../types'
import type { Notify } from './Incidents'

export function Settings({ data, updated, notify, error }: { data?: SettingsData; updated: (data: SettingsData) => void; notify: Notify; error?: string }) {
  return <><Heading title="Settings" description="Configure model providers, retrieval and the workspace appearance." />
    {data ? <SettingsForm data={data} updated={updated} notify={notify} /> : <State loading={!error} error={error} />}
  </>
}

function SettingsForm({ data, updated, notify }: { data: SettingsData; updated: (data: SettingsData) => void; notify: Notify }) {
  const [provider, setProvider] = useState(data.provider)
  const [model, setModel] = useState(data.model)
  const [key, setKey] = useState('')
  const [chat, setChat] = useState(data.chat_model)
  const [fallback, setFallback] = useState(data.fallback_provider ?? '')
  const [fallbackModel, setFallbackModel] = useState(data.fallback_model)
  const [testResult, setTestResult] = useState(data.connection_tests[provider])
  const [theme, setTheme] = useState(data.theme)
  const [size, setSize] = useState(data.chunk_size), [overlap, setOverlap] = useState(data.overlap), [topK, setTopK] = useState(data.top_k)
  const [reset, setReset] = useState(false)
  const action = useAction(notify)
  const payload = { provider, model, chat_model: chat, fallback_provider: fallback || null, fallback_model: fallbackModel, theme, chunk_size: size, overlap, top_k: topK, api_key: key || null }
  return <>
    <form className="side-stack" onSubmit={async e => { e.preventDefault(); const saved = await action.run(() => api<SettingsData>('/settings', 'PUT', payload), 'Settings saved'); if (saved) { setKey(''); updated(saved) } }}>
      <Card title="Model provider"><div className="form-grid">
        <div className="form-pair">
          <Field label="Provider"><select value={provider} onChange={e => { setProvider(e.target.value); setModel(e.target.value === data.provider ? data.model : ''); setKey('') }}><option value="offline">Offline</option><option value="gemini">Gemini</option><option value="groq">Groq</option><option value="openrouter">OpenRouter</option></select></Field>
          <Field label="Model identifier"><input value={model} onChange={e => setModel(e.target.value)} disabled={provider === 'offline'} maxLength={150} /></Field>
        </div>
        {provider !== 'offline' && <><Field label="API key"><input type="password" autoComplete="new-password" placeholder={data.configured[provider] ? 'Configured on backend' : 'Enter or configure in .env'} value={key} onChange={e => setKey(e.target.value)} /></Field><p className="muted">Keys entered here are held by the backend until it restarts. Use .env for persistent configuration.</p></>}
        <Button type="button" disabled={action.busy || provider === 'offline'} onClick={async () => { const result = await action.run(() => api<typeof testResult>('/settings/test', 'POST', payload), 'Provider model responded'); if (result) setTestResult(result); else setTestResult({ model, connected: false, tested_at: new Date().toISOString() }) }}>Test connection</Button>{testResult?.model === model && <p role="status">{testResult.connected ? "Last test succeeded" : "Last test failed"} · {new Date(testResult.tested_at).toLocaleString()}</p>}
      </div></Card>
      <details className="card"><summary>Advanced provider and retrieval settings</summary>
        <div className="form-grid">
          <Field label="Fast chat model (optional)"><input value={chat} onChange={e => setChat(e.target.value)} /></Field>
          <Field label="Authorized fallback provider"><select value={fallback} onChange={e => setFallback(e.target.value)}><option value="">None</option>{['openrouter', 'groq', 'gemini'].filter(name => name !== provider).map(name => <option key={name}>{name}</option>)}</select></Field>
          {fallback && <Field label="Fallback model (uses its backend API key)"><input required value={fallbackModel} onChange={e => setFallbackModel(e.target.value)} /></Field>}
        </div>
        <Card title="Retrieval"><div className="form-grid"><p className="muted">Embeddings: {data.embedding_model}</p><div className="form-pair">
          <Field label="Chunk size"><input type="number" min={200} max={1400} value={size} required onChange={e => setSize(Number(e.target.value))} /></Field>
          <Field label="Chunk overlap"><input type="number" min={0} max={400} value={overlap} required onChange={e => setOverlap(Number(e.target.value))} /></Field>
          <Field label="Top results"><input type="number" min={1} max={20} value={topK} required onChange={e => setTopK(Number(e.target.value))} /></Field>
        </div><p className="muted">Reindex the Knowledge Base after changing chunk settings.</p></div></Card>
      </details>
      <Card title="Appearance"><Field label="Theme"><select value={theme} onChange={e => setTheme(e.target.value as 'light' | 'dark')}><option value="light">Light</option><option value="dark">Dark</option></select></Field></Card>
      <div className="actions"><Button variant="primary" disabled={action.busy}>{action.busy ? 'Working…' : 'Save settings'}</Button></div>
    </form>
    <Card title="Synthetic dataset"><p className="muted">Sample records load when you start a demo.</p><Button onClick={() => setReset(true)}>Clear demo data</Button></Card>
    {reset && <Modal title="Clear demo data?" description="This removes demo incidents, related tickets and conversations, and sample documents and logs. Uploaded files are preserved." close={() => setReset(false)}><footer className="actions end"><Button onClick={() => setReset(false)}>Cancel</Button><Button variant="danger" disabled={action.busy} onClick={async () => { if (await action.run(() => api('/demo/reset?confirm=true', 'POST'), 'Synthetic evidence reset')) setReset(false) }}>Clear demo data</Button></footer></Modal>}
  </>
}
