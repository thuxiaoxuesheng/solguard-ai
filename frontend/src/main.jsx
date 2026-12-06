import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {
  Activity, ArrowDownUp, ArrowRight, ArrowUpRight, ChevronDown, CircleHelp, Code2,
  Crosshair, ExternalLink, FileJson, History, Layers3, Menu, Radar, RefreshCw,
  Shield, ShieldCheck, Wallet, X,
} from 'lucide-react';
import './style.css';

const TABS = [
  ['Treasury', Layers3], ['Swap guard', ArrowDownUp], ['Pool scout', Radar], ['Agent log', Activity],
];
const PHASES = {
  observed: 'Observation started', fetched_coingecko: 'Market data fetched', fetched_solana_rpc: 'Mainnet verified',
  evaluated_policy: 'Policy evaluated', alert: 'Risk alert', proposal: 'Proposal prepared',
};
const money = (x, digits = 2) => x == null ? '—' : new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: digits}).format(x);
const compact = x => x == null ? '—' : new Intl.NumberFormat('en-US', {notation: 'compact', style: 'currency', currency: 'USD', maximumFractionDigits: 2}).format(x);
const number = (x, digits = 2) => x == null ? '—' : new Intl.NumberFormat('en-US', {maximumFractionDigits: digits}).format(x);
const pct = x => x == null ? '—' : number(x, 1) + '%';
const short = x => x ? x.slice(0, 6) + '…' + x.slice(-5) : '—';
const time = value => value ? new Date(value).toISOString().slice(0, 19).replace('T', ' ') + ' UTC' : '—';

async function api(path, body) {
  const result = await fetch('/api/' + path, body == null ? undefined : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  });
  const data = await result.json();
  if (!result.ok) {
    const validation = Array.isArray(data.detail) ? data.detail.map(item => item.msg).join(' ') : data.detail;
    throw Object.assign(new Error(data.message || validation || 'Request failed.'), {data});
  }
  return data;
}

function Badge({decision}) {
  return decision && <span className={'verdict ' + decision.toLowerCase()}><i />{decision}</span>;
}

function Source({ids, result, open, label = 'Source'}) {
  const valid = [...new Set((ids || []).filter(id => result?.evidence?.[id]))];
  return valid.length > 0 && <button type="button" className="source" onClick={() => open(valid, result.evidence)}
    title="Show the API"><Code2 size={13}/>{label}{label === 'Source' && valid.length > 1 ? ' ' + valid.length : ''}</button>;
}

function Drawer({drawer, close}) {
  const modal = useRef(null);
  useEffect(() => {
    if (!drawer || !modal.current) return;
    modal.current.showModal();
    const current = modal.current;
    return () => current.close();
  }, [drawer]);
  return <dialog ref={modal} className="drawer" onCancel={close} onClick={event => {
    if (event.target === event.currentTarget) {
      const rect = modal.current.getBoundingClientRect();
      if (event.clientX < rect.left) close();
    }
  }}>
    {drawer && <>
      <div className="drawer-head"><div><span className="eyebrow"><Crosshair size={15}/> X-RAY ATTRIBUTION</span>
        <h2>Show the API</h2></div><button className="icon-btn" onClick={close} aria-label="Close evidence"><X size={22}/></button></div>
      <div className="drawer-body">
        {drawer.ids.map((id, index) => {
          const source = drawer.evidence[id];
          return <details key={id} open={index === 0}>
            <summary><div><strong>{source.label}</strong><small>{source.provider} · {source.method} · {source.http_status == null ? 'No response' : 'HTTP ' + source.http_status}</small></div><ChevronDown size={16}/></summary>
            <div className="raw">
              <time>{time(source.timestamp)}</time>
              <a href={source.endpoint} target="_blank" rel="noreferrer">{source.endpoint} <ExternalLink size={12}/></a>
              {source.error && <p className="error-text">{source.error}</p>}
              {source.selector && <code>{source.selector}</code>}
              {source.request && <><h4>Request</h4><pre>{JSON.stringify(source.request, null, 2)}</pre></>}
              <h4>JSON excerpt</h4><pre>{JSON.stringify(source.excerpt, null, 2)}</pre>
              <small className="hash">SHA-256 {source.response_sha256}</small>
            </div>
          </details>;
        })}
      </div>
    </>}
  </dialog>;
}

function Sparkline({points}) {
  if (!points?.length) return <div className="chart-empty">Price history unavailable</div>;
  const values = points.map(point => Number(point[1]));
  const min = Math.min(...values), max = Math.max(...values);
  const coordinates = values.map((value, i) => [i / Math.max(1, values.length - 1) * 520, 92 - (value - min) / (max - min || 1) * 79]);
  const line = coordinates.map(([x, y]) => x.toFixed(2) + ',' + y.toFixed(2)).join(' ');
  const change = values[0] ? (values.at(-1) / values[0] - 1) * 100 : 0;
  const color = change < 0 ? '#eb9e85' : '#bbf681';
  const last = coordinates.at(-1);
  return <div className="spark">
    <div className="spark-label"><strong>{money(values.at(-1), 6)}</strong><span style={{color}}>{change >= 0 ? '+' : ''}{pct(change)}</span></div>
    <svg viewBox="0 0 520 105" preserveAspectRatio="none" role="img" aria-label="Seven-day USD price history">
      <defs><linearGradient id="chart-fill" x2="0" y2="1"><stop stopColor={color} stopOpacity=".20"/><stop offset="1" stopColor={color} stopOpacity="0"/></linearGradient></defs>
      {[25, 50, 75, 100].map(y => <line key={y} x1="0" y1={y} x2="520" y2={y} stroke="#303537" strokeDasharray="3 5"/>)}
      <polygon points={'0,105 ' + line + ' 520,105'} fill="url(#chart-fill)"/>
      <polyline points={line} stroke={color} strokeWidth="2" fill="none" vectorEffect="non-scaling-stroke"/>
      <circle cx={last[0] - 2} cy={last[1]} r="3" fill={color}/>
    </svg>
    <div className="chart-axis"><span>{new Date(points[0][0]).toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'})}</span>
      <span>{new Date(points.at(-1)[0]).toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'})}</span></div>
  </div>;
}

function Panel({title, sub, meta, children, extra = ''}) {
  return <section className={'panel ' + extra}>
    <div className="panel-heading"><div><h2>{title}</h2>{sub && <p>{sub}</p>}</div>{meta}</div>
    {children}
  </section>;
}

function Metric({label, value, hint, ids, result, open, color}) {
  return <div className="metric"><div className="metric-top"><span>{label}</span><Source ids={ids} result={result} open={open}/></div>
    <strong style={{color}}>{value}</strong>{hint && <small>{hint}</small>}</div>;
}

function Rules({result, open, rules = result.rules}) {
  if (!rules?.length) return <p className="empty">No policy flags for this observation.</p>;
  return <div className="rules">{rules.map((entry, i) => <div className="rule" key={entry.code + i}>
    <span className={'rule-dot ' + entry.severity.toLowerCase()} />
    <div><strong>{entry.code.replaceAll('_', ' ').toLowerCase()}</strong><p>{entry.text}</p>
      {typeof entry.threshold === 'number' && <small>Observed {number(entry.actual, 2)} · Threshold {number(entry.threshold)}</small>}
      {typeof entry.actual === 'string' && !entry.threshold && <code title={entry.actual}>{short(entry.actual)}</code>}</div>
    <Source ids={entry.sources} result={result} open={open}/>
  </div>)}</div>;
}

function Treasury({result, config, address, setAddress, run, mode, open, toSwap, activateLive, busy}) {
  const market = result?.market;
  const p = config?.policy;
  const knownConcentration = result?.holdings[0]?.weight_pct;
  const policySource = code => result?.rules.find(rule => rule.code === code || rule.code === 'COVERAGE')?.sources;
  return <>
    <Panel title="Treasury address" meta={<Badge decision={result?.decision}/>} extra="address-panel">
      <form className="address-form" onSubmit={event => {event.preventDefault(); run(address);}}>
        <input aria-label="Solana treasury address" value={address} onChange={event => setAddress(event.target.value)}
          readOnly={mode === 'replay'} placeholder="Enter a Solana public address" required/>
        <button className="primary" disabled={busy || mode === 'replay'}><Crosshair size={17}/> Audit wallet</button>
      </form>
      <div className="presets"><span>Public presets</span>{config?.presets.map(preset => <button key={preset.address} className="chip"
        onClick={() => {setAddress(preset.address); mode === 'replay' ? activateLive(preset.address) : run(preset.address);}}>{preset.label} <ArrowUpRight size={12}/></button>)}</div>
      {result && <p className="scan-stamp">{result.direct_token_account ? 'Direct token account' : 'Address-level holdings'} · {time(result.observed_at)}
        {' · '}<a href={'https://explorer.solana.com/address/' + result.address} target="_blank" rel="noreferrer">{short(result.address)} <ExternalLink size={11}/></a></p>}
    </Panel>
    {result && <>
      <div className="metrics">
        <Metric label="Priced holdings" value={money(result.total_usd)} hint={result.priced_mints + ' / ' + result.total_mints + ' mints priced'} ids={result.sources} result={result} open={open}/>
        <Metric label="Largest position" value={pct(result.concentration_pct ?? knownConcentration)}
          hint={result.concentration_pct == null ? 'Share of priced holdings only' : 'Policy ceiling ' + (p?.max_concentration_pct ?? '—') + '%'}
          color={Number(result.concentration_pct) > p?.max_concentration_pct ? 'var(--amber)' : undefined}
          ids={policySource('CONCENTRATION')} result={result} open={open}/>
        <Metric label="Stablecoin reserve" value={pct(result.stable_pct)} hint={'Policy floor ' + (p?.min_stable_pct ?? '—') + '%'}
          color={result.stable_pct != null && Number(result.stable_pct) < p?.min_stable_pct ? 'var(--amber)' : undefined}
          ids={policySource('STABLE_RESERVE')} result={result} open={open}/>
      </div>
      <div className="treasury-grid">
        <Panel title="Asset exposure" sub="Balances and mint controls verified on Solana" extra="holdings">
          {result.holdings.length ? <div className="table-wrap"><table><thead><tr><th>Asset</th><th>USD value</th><th>Weight</th><th>Controls</th><th>Evidence</th></tr></thead>
            <tbody>{result.holdings.map(row => <tr key={row.mint}>
              <td><strong>{row.symbol}</strong><small title={row.mint}>{short(row.mint)}</small></td>
              <td>{money(row.value_usd)}<small>{number(row.amount, 6)} units</small></td>
              <td>{pct(row.weight_pct)}</td>
              <td><span className={row.rules.some(rule => rule.severity !== 'INFO') ? 'flag amber' : 'flag'}>
                {row.authority.verified ? row.authority.freeze_authority ? 'Freeze active' : row.authority.mint_authority ? 'Mint active' : 'Revoked' : 'Unverified'}
              </span></td>
              <td><Source ids={row.sources} result={result} open={open}/></td>
            </tr>)}</tbody></table></div> : <p className="empty">No nonzero token or native SOL balances found.</p>}
        </Panel>
        <Panel title={(market?.symbol || '') + ' market context'} sub="USD reference · 7-day trend" meta={<Source ids={[...market.metadata_sources, ...market.chart_sources]} result={result} open={open}/>}>
          <div className="market"><Sparkline points={market.sparkline}/>
            <div className="market-stats">
              {[[compact(market.liquidity_usd), 'Pool liquidity'], [compact(market.volume_24h_usd), '24h volume'],
                [compact(market.fdv_usd), 'FDV'], [pct(market.change_24h_pct), '24h change']].map(([value, label]) =>
                <div key={label}><span>{label}</span><strong>{value}</strong><Source ids={market.pool_sources} result={result} open={open}/></div>)}
            </div>
          </div>
        </Panel>
      </div>
      <Panel title="Treasury policy receipt" meta={<Source ids={result.sources} result={result} open={open} label="Show the API"/>}>
        <Rules result={result} open={open} rules={[...result.rules, ...result.holdings.flatMap(row => row.rules)]}/>
        {result.proposal && <div className="inline-note"><div><strong>Rebalance candidate</strong>
          <p>Review a swap of {number(result.proposal.amount, 8)} {result.holdings.find(row => row.mint === result.proposal.input_mint)?.symbol} into USDC.</p></div>
          <Source ids={result.proposal.sources} result={result} open={open}/>
          {result.proposal.governance_review_required && <small>Governance authorization required</small>}
          {mode === 'live' && <button className="soft" onClick={() => toSwap(result.proposal)}>Review swap <ArrowRight size={14}/></button>}</div>}
      </Panel>
    </>}
  </>;
}

function SwapGuard({result, swap, setSwap, mode, replay, scenario, setScenario, run, open, wallet, draft, draftResult, busy, config}) {
  const matchingDraft = result && result.input_mint === swap.input_mint && result.output_mint === swap.output_mint &&
    Number(result.amount) === Number(swap.amount);
  return <>
    <Panel title="Proposed swap" sub={mode === 'replay' ? 'Choose an exact-input quote captured on Solana mainnet.' : 'Enter mint addresses and a human-readable amount.'}
      meta={<Badge decision={result?.decision}/>}>
      {mode === 'replay' ? <div className="preset-row">
        {['swap', 'large_swap'].filter(name => replay?.[name]).map(name =>
          <button key={name} className={'chip ' + (scenario === name ? 'selected' : '')} onClick={() => setScenario(name)}>
            {number(replay[name].amount, 6)} SOL → USDC</button>)}
        {replay?.capture_note && <p>{replay.capture_note}</p>}
        {!replay && <p>Waiting for recorded evidence.</p>}
      </div> : <form className="swap-form" onSubmit={event => {event.preventDefault(); run(swap);}}>
        <label>Input mint<input value={swap.input_mint} onChange={event => setSwap({...swap, input_mint: event.target.value})} required/></label>
        <label>Output mint<input value={swap.output_mint} onChange={event => setSwap({...swap, output_mint: event.target.value})} required/></label>
        <label>Amount<input inputMode="decimal" value={swap.amount} onChange={event => setSwap({...swap, amount: event.target.value})} required/></label>
        <button className="primary" disabled={busy}><ShieldCheck size={17}/> Check swap</button>
      </form>}
    </Panel>
    {result && <>
      <div className="metrics">
        <Metric label="CoinGecko USD reference" value={money(result.market_reference_usd, 8)} hint="USD per output token"
          ids={result.metric_sources.reference} result={result} open={open}/>
        <Metric label="Effective USD execution" value={money(result.effective_output_usd, 8)} hint={(result.provider || 'DEX') + ' quote · USD per output token'}
          ids={[...result.metric_sources.quote, ...result.metric_sources.reference]} result={result} open={open}/>
        <Metric label="Adverse deviation" value={result.minimum_deviation_bps == null ? '—' : number(result.minimum_deviation_bps, 1) + ' bps'}
          hint="At minimum quoted output" ids={result.metric_sources.deviation} result={result} open={open}/>
        <Metric label="Largest leg / pool liquidity" value={pct(result.depth_ratio_pct)} hint="Trade size relative to USD liquidity"
          ids={result.metric_sources.depth} result={result} open={open}/>
      </div>
      <Panel title="Policy decision" sub={time(result.quote_at || result.observed_at)} meta={<Source ids={result.sources} result={result} open={open} label="Show the API"/>}>
        <Rules result={result} open={open}/>
        {result.output_amount != null && <div className="inline-note"><p>Quoted output <b>{number(result.output_amount, 9)}</b> · Minimum output <b>{number(result.minimum_output, 9)}</b></p>
          <Source ids={result.metric_sources.quote} result={result} open={open}/></div>}
      </Panel>
      {result.route.length > 0 && <Panel title="Route liquidity" sub="GeckoTerminal / CoinGecko reserves for the exact pools in the route">
        <div className="table-wrap"><table><thead><tr><th>DEX / pool</th><th>Liquidity</th><th>Trade / liquidity</th><th>Sizing method</th><th>Evidence</th></tr></thead>
          <tbody>{result.route.map((leg, i) => <tr key={leg.pool + i}><td><strong>{leg.label}</strong><small>{short(leg.pool)}</small></td>
            <td>{compact(leg.liquidity_usd)}</td><td>{pct(leg.trade_to_pool_pct)}</td><td>{leg.estimate}</td>
            <td><Source ids={leg.sources} result={result} open={open}/></td></tr>)}</tbody></table></div>
      </Panel>}
      {mode === 'live' && matchingDraft && result.decision === 'ALLOW' && <Panel title="Unsigned rebalance" sub="Recheck the quote and simulate with the connected wallet address before preparation." extra="draft">
        <div className="draft-controls"><button className="primary" disabled={!wallet || busy} onClick={draft}><FileJson size={17}/> Build unsigned transaction</button>
          {!wallet && <small>Connect Phantom or Solflare to supply the fee payer.</small>}
          <a className="soft" href={'solana-action:' + encodeURIComponent(window.location.origin + '/api/actions/rebalance?' + new URLSearchParams({
            input_mint: result.input_mint, output_mint: result.output_mint, amount: result.amount,
          }))}>Open Solana Action <ArrowUpRight size={14}/></a></div>
        {draftResult && <div className="inline-note"><p>{draftResult.message}</p><Source ids={draftResult.receipt?.sources} result={draftResult.receipt} open={open}/>
          {draftResult.transaction && <a className="soft" download="solguard-unsigned.json"
            href={'data:application/json;charset=utf-8,' + encodeURIComponent(JSON.stringify({type: 'transaction', transaction: draftResult.transaction}, null, 2))}>Download JSON</a>}</div>}
      </Panel>}
    </>}
  </>;
}

function Scout({result, open, toSwap, mode, config}) {
  return <Panel title="Long-tail pool scout" sub={'Trending and new markets with ' + compact(config?.policy?.scout_min_pool_usd) + '–' +
    compact(config?.policy?.max_scout_pool_usd) + ' in reported reserves.'}
    meta={<Source ids={result?.sources} result={result} open={open} label="Discovery sources"/>}>
    {result?.pools.length > 0 ? <div className="pool-grid">
      {result.pools.map(pool => <article className="pool" key={pool.address}>
        <div className="pool-head"><span className="chip"><Radar size={14}/>{pool.discovery}</span><Badge decision={pool.risk.decision}/></div>
        <h3 title={pool.name}>{pool.name}</h3><div className="pool-mint" title={pool.mint}>{short(pool.mint)}</div>
        <div className="pool-stats">
          {[[compact(pool.liquidity_usd), 'Liquidity'], [compact(pool.volume_24h_usd), '24h volume'], [pct(pool.change_24h_pct), '24h change'],
            [compact(pool.fdv_usd), 'FDV'], [money(pool.price_usd, 10), 'Token USD'], [pool.risk.score + '/100', 'Risk score']].map(([value, label]) =>
            <div key={label}><span>{label}</span><strong>{value}</strong>
              <Source ids={label === 'Risk score' ? pool.risk.sources : pool.sources} result={result} open={open}/></div>)}
        </div>
        <details className="pool-flags"><summary>Mint and liquidity policy <ChevronDown size={15}/></summary><Rules result={result} rules={pool.risk.rules} open={open}/></details>
        {mode === 'live' && <button className="text-btn" onClick={() => toSwap({input_mint: config.sol, output_mint: pool.mint, amount: '0.1'})}>Check a route <ArrowRight size={14}/></button>}
      </article>)}
    </div> : <p className="empty">{result ? 'No pools matched the liquidity band in this scan.' : 'Run the scout to see screened pools.'}</p>}
  </Panel>;
}

function Timeline({result, open}) {
  return <Panel title="Agent activity" sub={result?.derived_from_receipts ?
    'Sequence reconstructed from saved API timestamps' : 'Persisted watchdog transitions and their policy evidence'}>
    {result?.events.length ? <ol className="timeline">{result.events.map(event => <li key={event.id}>
      <span className={'event-icon ' + event.phase}>{event.phase === 'alert' ? <Shield size={16}/> : <Activity size={16}/>}</span>
      <div className="event-text"><strong>{PHASES[event.phase] || event.phase}</strong><span title={event.subject}>{event.subject.length > 24 ? short(event.subject) : event.subject}</span>
        <p>{event.detail}</p></div><div className="event-meta"><time>{time(event.timestamp)}</time><Source ids={event.sources} result={result} open={open}/></div>
    </li>)}</ol> : <p className="empty">The watchdog timeline will populate as the first sweep runs.</p>}
  </Panel>;
}

const HERO = {
  Treasury: ['Treasury risk console', 'See where a Solana treasury is exposed, what backs each valuation, and which policy needs attention.'],
  'Swap guard': ['Swap safety guard', 'Compare an executable quote with CoinGecko, inspect the actual route, and verify mint controls before approval.'],
  'Pool scout': ['Long-tail pool scout', 'Screen trending and newly indexed Solana markets using pool liquidity and on-chain mint controls.'],
  'Agent log': ['Watchdog activity', 'Follow the autonomous agent from market observation to an evidence-backed alert or rebalance candidate.'],
};

function App() {
  const [tab, setTab] = useState('Treasury');
  const [config, setConfig] = useState(null);
  const [replay, setReplay] = useState(null);
  const [mode, setMode] = useState('replay');
  const [live, setLive] = useState({});
  const [address, setAddress] = useState('');
  const [swap, setSwap] = useState({input_mint: '', output_mint: '', amount: '1'});
  const [scenario, setScenario] = useState('swap');
  const [status, setStatus] = useState({});
  const [drawer, setDrawer] = useState(null);
  const [walletMenu, showWalletMenu] = useState(false);
  const [wallet, setWallet] = useState('');
  const [walletError, setWalletError] = useState('');
  const [draftResult, setDraftResult] = useState(null);
  const [navOpen, setNavOpen] = useState(false);
  const activeWallet = useRef(null);

  useEffect(() => {
    api('config').then(data => {
      setConfig(data);
      setAddress(value => value || data.presets[0].address);
      setSwap(value => ({...value, input_mint: value.input_mint || data.sol, output_mint: value.output_mint || data.usdc}));
    }).catch(error => setStatus(previous => ({...previous, app: {error: error.message}})));
    api('replay').then(setReplay).catch(() => setMode('live'));
  }, []);

  useEffect(() => {
    const provider = activeWallet.current;
    if (!wallet || !provider?.on) return;
    const changed = publicKey => {
      setWallet(publicKey?.toString() || '');
      setDraftResult(null);
    };
    const disconnected = () => changed(null);
    provider.on('accountChanged', changed);
    provider.on('disconnect', disconnected);
    return () => {
      provider.off?.('accountChanged', changed);
      provider.off?.('disconnect', disconnected);
    };
  }, [wallet]);

  async function load(key, path = key, body) {
    setStatus(previous => ({...previous, [key]: {busy: true}}));
    try {
      const data = await api(path, body);
      setLive(previous => ({...previous, [key]: data}));
    } catch (error) {
      setStatus(previous => ({...previous, [key]: {error: error.message}}));
      return;
    }
    setStatus(previous => ({...previous, [key]: {}}));
  }

  useEffect(() => {
    if (mode !== 'live' || !config) return;
    if (tab === 'Treasury' && !live.audit && !status.audit?.busy) load('audit', 'audit', {address: address || config.presets[0].address});
    if (tab === 'Pool scout' && !live.scout && !status.scout?.busy) load('scout');
    if (tab === 'Agent log') {
      load('timeline');
      const interval = setInterval(() => api('timeline').then(data => setLive(previous => ({...previous, timeline: data}))).catch(() => {}), 5000);
      return () => clearInterval(interval);
    }
  }, [mode, tab, config]);

  const replayAddress = replay?.audit.address || address;
  const key = {'Treasury': 'audit', 'Swap guard': 'swap', 'Pool scout': 'scout', 'Agent log': 'timeline'}[tab];
  const result = mode === 'replay' ? replay?.[key === 'swap' ? scenario : key] : live[key];
  const busy = mode === 'live' && Boolean(status[key]?.busy || status.draft?.busy && key === 'swap');
  const error = status.app?.error || (mode === 'live' ? status[key]?.error : null);
  const open = (ids, evidence) => setDrawer({ids, evidence});
  function chooseTab(name) { setTab(name); setNavOpen(false); }
  function runAudit(nextAddress) { load('audit', 'audit', {address: nextAddress}); }
  function runSwap(nextSwap) { setDraftResult(null); load('swap', 'swap', nextSwap); }
  function toSwap(nextSwap) {
    const {input_mint, output_mint, amount} = nextSwap;
    const data = {input_mint, output_mint, amount};
    setSwap(data); chooseTab('Swap guard'); runSwap(data);
  }
  async function connect(name) {
    try {
      const provider = name === 'Phantom' ? window.phantom?.solana : window.solflare;
      if (!provider) throw new Error(name + ' was not detected in this browser.');
      const response = await provider.connect();
      const address = (response?.publicKey || provider.publicKey)?.toString();
      if (!address) throw new Error('The wallet did not provide a public address.');
      activeWallet.current = provider;
      setWallet(address);
      setWalletError('');
      showWalletMenu(false);
    } catch (error) { setWalletError(error.message); }
  }
  async function disconnect() {
    await activeWallet.current?.disconnect();
    activeWallet.current = null;
    setWallet('');
    setDraftResult(null);
  }
  async function draft() {
    setStatus(previous => ({...previous, draft: {busy: true}}));
    const {input_mint, output_mint, amount} = result;
    try {
      setDraftResult(await api('draft', {account: wallet, swap: {input_mint, output_mint, amount}}));
    } catch (error) {
      setDraftResult(error.data || {message: error.message});
    } finally {
      setStatus(previous => ({...previous, draft: {}}));
    }
  }

  return <div className="shell">
    <aside className={'sidebar ' + (navOpen ? 'expanded' : '')}>
      <a className="brand" href="/" aria-label="SolGuard AI home"><img src="/mark.svg" alt="" width="39" height="39"/>
        <span>SolGuard<span className="brand-ai"> AI</span><small>Solana risk agent</small></span></a>
      <nav aria-label="Workspace">{TABS.map(([name, Icon]) => <button key={name} className={tab === name ? 'active' : ''}
        aria-current={tab === name ? 'page' : undefined} onClick={() => chooseTab(name)}><Icon size={18}/>{name}{tab === name && <i/>}</button>)}</nav>
      <div className="sidebar-bottom"><a href="/docs" target="_blank" rel="noreferrer"><CircleHelp size={16}/> API reference <ArrowUpRight size={13}/></a>
        <div className="network"><span className="status-dot"/><div><strong>Solana Mainnet</strong><small>On-chain verification</small></div></div></div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="breadcrumb"><button className="icon-btn mobile-menu" aria-label="Toggle navigation" onClick={() => setNavOpen(!navOpen)}><Menu size={21}/></button>
          <span>Workspace</span><span className="slash">/</span><strong>{tab}</strong></div>
        <div className="header-controls">
          <div className="segmented" aria-label="Data mode"><button aria-pressed={mode === 'live'} onClick={() => setMode('live')}><span className="status-dot"/> <span>Live</span></button>
            {replay && <button aria-pressed={mode === 'replay'} onClick={() => setMode('replay')}><History size={15}/> <span>Replay</span></button>}</div>
          <div className="wallet-wrap"><button className="soft wallet-btn" onClick={() => showWalletMenu(!walletMenu)} aria-expanded={walletMenu}><Wallet size={16}/>
            <span>{wallet ? short(wallet) : 'Connect wallet'}</span></button>
            {walletMenu && <div className="wallet-menu">
              {wallet ? <button onClick={() => disconnect().catch(error => setWalletError(error.message))}>Disconnect {short(wallet)}</button> : <><button onClick={() => connect('Phantom')}>Phantom</button><button onClick={() => connect('Solflare')}>Solflare</button></>}
              {walletError && <p role="status">{walletError}</p>}
            </div>}
          </div>
        </div>
      </header>
      <main>
        <section className="hero">
          <div className="hero-copy"><div className="eyebrow"><ShieldCheck size={16}/> SOLANA POLICY AGENT</div><h1>{HERO[tab][0]}</h1><p>{HERO[tab][1]}</p></div>
          <div className="radar-graphic" aria-hidden="true"><div className="radar-cross"/><div className="ring ring-1"/><div className="ring ring-2"/><div className="ring ring-3"/>
            <div className="ring ring-4"/><ShieldCheck size={81}/><i className="blip one"/><i className="blip two"/><i className="blip three"/></div>
        </section>
        <div className="mode-line">
          <div>{mode === 'replay' ? <><History size={16}/><strong>Recorded mainnet run</strong><time>{time(replay?.captured_at)}</time></> :
            <><span className="status-dot"/><strong>Live mode</strong><span>Market and mainnet receipts</span></>}</div>
          {mode === 'replay' ? <button className="text-btn" onClick={() => setMode('live')}>Switch to live <ArrowUpRight size={14}/></button> :
            key !== 'swap' && <button className="text-btn" disabled={busy} onClick={() => key === 'audit' ? runAudit(address) : load(key)}><RefreshCw size={14}/> Refresh</button>}
        </div>
        {busy && <div className="feedback" role="status"><RefreshCw size={16} className="spin"/> Collecting fresh evidence…</div>}
        {error && <div className="feedback error-text" role="alert">{error}{replay && <button className="text-btn" onClick={() => setMode('replay')}>Load recorded run</button>}</div>}
        {mode === 'live' && result?.complete === false && <div className="feedback" role="status">Some live sources are unavailable.
          {replay && <button className="text-btn" onClick={() => setMode('replay')}>Load recorded run <ArrowRight size={14}/></button>}</div>}
        {tab === 'Treasury' && <Treasury result={result} config={config} address={mode === 'replay' ? replayAddress : address}
          setAddress={setAddress} run={runAudit} mode={mode} open={open} toSwap={toSwap} busy={busy}
          activateLive={value => {setMode('live'); runAudit(value);}}/>}
        {tab === 'Swap guard' && <SwapGuard {...{result, swap, setSwap, mode, replay, scenario, setScenario, open, wallet, draft, draftResult, busy, config}} run={runSwap}/>}
        {tab === 'Pool scout' && <Scout {...{result, open, toSwap, mode, config}}/>}
        {tab === 'Agent log' && <Timeline result={result} open={open}/>}
        <footer><a href="https://www.coingecko.com/en/api/" target="_blank" rel="noreferrer">Powered by CoinGecko API <ArrowUpRight size={12}/></a>
          <a href="https://www.geckoterminal.com/" target="_blank" rel="noreferrer">On-chain data by GeckoTerminal <ArrowUpRight size={12}/></a>
          <span>SolGuard AI · {mode === 'replay' ? 'Timestamped replay' : 'Mainnet'}</span></footer>
      </main>
    </div>
    <Drawer drawer={drawer} close={() => setDrawer(null)}/>
  </div>;
}

createRoot(document.getElementById('root')).render(<App/>);
