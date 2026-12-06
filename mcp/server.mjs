#!/usr/bin/env node
import {createInterface} from 'node:readline';

const base = new URL(process.env.SOLGUARD_URL || 'http://127.0.0.1:8787');
const mintField = {type: 'string', minLength: 32, maxLength: 44, description: 'Solana mainnet address in base58.'};
const amountField = {type: 'string', pattern: '^([0-9]+)([.][0-9]+)?$', description: 'Exact input in human-readable token units.'};
const swapFields = {input_mint: mintField, output_mint: mintField, amount: amountField};
const schema = (properties, required) => ({type: 'object', properties, required, additionalProperties: false});
const readOnly = {readOnlyHint: true, destructiveHint: false, openWorldHint: true};
const tools = {
  audit_solana_treasury: {
    description: 'Audit owned SPL and Token-2022 balances, allocation policy and verified mint controls.',
    inputSchema: schema({address: mintField}, ['address']),
    route: 'audit',
  },
  check_solana_swap_safety: {
    description: 'Compare an executable Solana quote to CoinGecko references and inspect routed pool depth.',
    inputSchema: schema(swapFields, Object.keys(swapFields)),
    route: 'swap',
  },
  scout_long_tail_solana_pools: {
    description: 'Screen trending and new Solana pools with market and mainnet mint evidence.',
    inputSchema: schema({}, []),
    route: 'scout',
  },
  draft_rebalance_action: {
    description: 'Recheck a proposed swap and simulate a serialized unsigned transaction for a public wallet signer.',
    inputSchema: schema({account: mintField, ...swapFields}, ['account', ...Object.keys(swapFields)]),
    route: 'draft',
  },
};
const manifest = Object.entries(tools).map(([name, {inputSchema, description}]) =>
  ({name, description, inputSchema, annotations: readOnly}));
const send = (id, result) => process.stdout.write(JSON.stringify({jsonrpc: '2.0', id, result}) + '\n');
const fail = (id, code, message) => process.stdout.write(JSON.stringify({jsonrpc: '2.0', id, error: {code, message}}) + '\n');
const inflight = new Map();
const versions = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'];
let initialized = false;

function valid(args, inputSchema) {
  return args && typeof args === 'object' && !Array.isArray(args) &&
    inputSchema.required.every(key => Object.hasOwn(args, key)) &&
    Object.entries(args).every(([key, value]) => {
      const property = inputSchema.properties[key];
      return property && typeof value === 'string' && value.length >= (property.minLength || 1) &&
        value.length <= (property.maxLength || 42) && (!property.pattern || new RegExp(property.pattern).test(value));
    });
}

async function dispatch(message) {
  const {id, method, params} = message;
  if (method === 'notifications/cancelled') {
    inflight.get(params?.requestId)?.abort();
    return;
  }
  if (id === undefined) return;
  if (method === 'initialize') {
    initialized = true;
    send(id, {protocolVersion: versions.includes(params?.protocolVersion) ? params.protocolVersion : versions[0],
      capabilities: {tools: {listChanged: false}}, serverInfo: {name: 'solguard-ai', version: '1.0.0'}});
    return;
  }
  if (method === 'ping') return send(id, {});
  if (!initialized) return fail(id, -32002, 'Initialize the MCP session first.');
  if (method === 'tools/list') return send(id, {tools: manifest});
  if (method !== 'tools/call') return fail(id, -32601, 'Method not found.');
  const tool = Object.hasOwn(tools, params?.name) ? tools[params.name] : undefined;
  const args = params?.arguments || {};
  if (!tool || !valid(args, tool.inputSchema)) return fail(id, -32602, 'Unknown tool or invalid arguments.');
  const controller = new AbortController();
  inflight.set(id, controller);
  try {
    const {account, ...swap} = args;
    const body = tool.route === 'draft' ? {account, swap} : args;
    const request = tool.route === 'scout' ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)};
    const response = await fetch(new URL('/api/' + tool.route, base), {
      ...request, signal: AbortSignal.any([controller.signal, AbortSignal.timeout(90000)]),
    });
    const result = await response.json();
    send(id, {content: [{type: 'text', text: JSON.stringify(result)}], structuredContent: result, isError: !response.ok});
  } catch (error) {
    if (!controller.signal.aborted) send(id, {content: [{type: 'text', text: 'SolGuard API unavailable: ' + error.message}], isError: true});
  } finally {
    inflight.delete(id);
  }
}

const input = createInterface({input: process.stdin, terminal: false});
input.on('line', line => {
  if (!line.trim()) return;
  let request;
  try { request = JSON.parse(line); }
  catch { fail(null, -32700, 'Parse error.'); return; }
  if (request?.jsonrpc !== '2.0' || typeof request?.method !== 'string') {
    fail(request?.id ?? null, -32600, 'Invalid request.');
    return;
  }
  dispatch(request).catch(() => fail(request.id ?? null, -32603, 'Internal MCP error.'));
});
