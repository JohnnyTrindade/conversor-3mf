// uso: node converter_node.mjs <molde.3mf> <modelo.3mf> <saida.3mf> [slotsJSON]
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { basename } from "node:path";
const require = createRequire(import.meta.url);
const S = require("../src/nucleo.js");
const chaves = JSON.parse(readFileSync(process.env.CHAVES_FILAMENTO, "utf8"));

const [molde, modelo, saida, slotsJson] = process.argv.slice(2);
const ace = await S.lerMolde(new Uint8Array(readFileSync(molde)), basename(molde));
if (slotsJson) {
  for (const m of JSON.parse(slotsJson)) Object.assign(ace.slots[m.slot - 1], m, { cor: S.normalizar(m.cor || ace.slots[m.slot - 1].cor) });
  for (const s of ace.slots) s.nome = S.nomeDaCor(s.cor);
}
const t0 = Date.now();
const projeto = await S.lerProjeto(new Uint8Array(readFileSync(modelo)), basename(modelo));
const r = await S.converter(projeto, ace, chaves);
writeFileSync(saida, r.bytes);
console.log(JSON.stringify({ ms: Date.now() - t0, mapa: r.plano.mapa, avisos: r.avisos }));
