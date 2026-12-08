/* conversor3mf (web) — núcleo da conversão (porte do conversor3mf em Python).
 * Roda no navegador e no Node 22+ (usa CompressionStream/DecompressionStream).
 * Nada sai do computador: o 3MF é lido e gravado na memória.
 */
(function (raiz) {
  "use strict";

  // ---------------------------------------------------------------- utilidades
  const utf8 = new TextDecoder("utf-8");
  const paraUtf8 = new TextEncoder();
  const ehDigito = (s) => typeof s === "string" && /^[0-9]+$/.test(s);
  const graus = (r) => (r * 180) / Math.PI;
  const rad = (g) => (g * Math.PI) / 180;
  const mod = (a, b) => ((a % b) + b) % b;

  /** round() do Python: arredonda .5 para o par. */
  function roundPy(x) {
    const r = Math.round(x);
    if (Math.abs(x % 1) === 0.5 && r % 2 !== 0) return r - 1;
    return r;
  }

  function* permutacoes(lista, k) {
    if (k === 0) { yield []; return; }
    for (let i = 0; i < lista.length; i++) {
      const resto = lista.slice(0, i).concat(lista.slice(i + 1));
      for (const p of permutacoes(resto, k - 1)) yield [lista[i], ...p];
    }
  }

  // ---------------------------------------------------------------- zip
  let tabelaCrc = null;
  function crc32(bytes) {
    if (!tabelaCrc) {
      tabelaCrc = new Uint32Array(256);
      for (let n = 0; n < 256; n++) {
        let c = n;
        for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
        tabelaCrc[n] = c >>> 0;
      }
    }
    let c = 0xffffffff;
    for (let i = 0; i < bytes.length; i++) c = tabelaCrc[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  }

  async function passarPor(stream, bytes) {
    const resposta = new Response(new Blob([bytes]).stream().pipeThrough(stream));
    return new Uint8Array(await resposta.arrayBuffer());
  }

  class ArquivoInvalido extends Error {}

  /** Lê um zip (com suporte a zip64). Devolve {nomes, ler(nome) -> Promise<Uint8Array>, tem(nome)}. */
  function abrirZip(bytes) {
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let fim = -1;
    for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 65557); i--) {
      if (dv.getUint32(i, true) === 0x06054b50) { fim = i; break; }
    }
    if (fim < 0) throw new ArquivoInvalido("não é um arquivo 3MF válido (zip não encontrado)");
    let total = dv.getUint16(fim + 10, true);
    let inicio = dv.getUint32(fim + 16, true);
    if ((total === 0xffff || inicio === 0xffffffff) && fim >= 20 && dv.getUint32(fim - 20, true) === 0x07064b50) {
      const z64 = Number(dv.getBigUint64(fim - 12, true));
      total = Number(dv.getBigUint64(z64 + 32, true));
      inicio = Number(dv.getBigUint64(z64 + 48, true));
    }
    const entradas = new Map();
    const ordem = [];
    let p = inicio;
    for (let i = 0; i < total; i++) {
      if (dv.getUint32(p, true) !== 0x02014b50) throw new ArquivoInvalido("zip corrompido");
      const metodo = dv.getUint16(p + 10, true);
      let comprimido = dv.getUint32(p + 20, true);
      let tamanho = dv.getUint32(p + 24, true);
      const nNome = dv.getUint16(p + 28, true);
      const nExtra = dv.getUint16(p + 30, true);
      const nComent = dv.getUint16(p + 32, true);
      let local = dv.getUint32(p + 42, true);
      const nome = utf8.decode(bytes.subarray(p + 46, p + 46 + nNome));
      let e = p + 46 + nNome;
      const fimExtra = e + nExtra;
      while (e + 4 <= fimExtra) {
        const id = dv.getUint16(e, true);
        const n = dv.getUint16(e + 2, true);
        if (id === 1) {
          let q = e + 4;
          if (tamanho === 0xffffffff) { tamanho = Number(dv.getBigUint64(q, true)); q += 8; }
          if (comprimido === 0xffffffff) { comprimido = Number(dv.getBigUint64(q, true)); q += 8; }
          if (local === 0xffffffff) { local = Number(dv.getBigUint64(q, true)); q += 8; }
        }
        e += 4 + n;
      }
      entradas.set(nome, { metodo, comprimido, tamanho, local });
      ordem.push(nome);
      p += 46 + nNome + nExtra + nComent;
    }
    return {
      nomes: ordem,
      tem: (nome) => entradas.has(nome),
      async ler(nome) {
        const ent = entradas.get(nome);
        if (!ent) throw new ArquivoInvalido(`o 3MF não tem ${nome}`);
        const l = ent.local;
        const dados = l + 30 + dv.getUint16(l + 26, true) + dv.getUint16(l + 28, true);
        const bruto = bytes.subarray(dados, dados + ent.comprimido);
        if (ent.metodo === 0) return bruto;
        if (ent.metodo === 8) return passarPor(new DecompressionStream("deflate-raw"), bruto);
        throw new ArquivoInvalido(`compressão ${ent.metodo} não suportada em ${nome}`);
      },
      async texto(nome) { return utf8.decode(await this.ler(nome)); },
    };
  }

  /** Grava um zip a partir de [{nome, dados: Uint8Array}]. Devolve Uint8Array. */
  async function gravarZip(arquivos) {
    const partes = [];
    const central = [];
    let posicao = 0;
    const agora = new Date();
    const hora = (agora.getHours() << 11) | (agora.getMinutes() << 5) | (agora.getSeconds() >> 1);
    const data = ((agora.getFullYear() - 1980) << 9) | ((agora.getMonth() + 1) << 5) | agora.getDate();
    for (const { nome, dados } of arquivos) {
      const nomeBytes = paraUtf8.encode(nome);
      const crc = crc32(dados);
      const comprimido = await passarPor(new CompressionStream("deflate-raw"), dados);
      const usar64 = dados.length >= 0xffffffff || comprimido.length >= 0xffffffff || posicao >= 0xffffffff;
      if (usar64) throw new Error(`arquivo grande demais dentro do 3MF: ${nome}`);
      const cab = new DataView(new ArrayBuffer(30));
      cab.setUint32(0, 0x04034b50, true);
      cab.setUint16(4, 20, true);
      cab.setUint16(6, 0x0800, true); // nome em UTF-8
      cab.setUint16(8, 8, true);
      cab.setUint16(10, hora, true);
      cab.setUint16(12, data, true);
      cab.setUint32(14, crc, true);
      cab.setUint32(18, comprimido.length, true);
      cab.setUint32(22, dados.length, true);
      cab.setUint16(26, nomeBytes.length, true);
      cab.setUint16(28, 0, true);
      partes.push(new Uint8Array(cab.buffer), nomeBytes, comprimido);
      const cd = new DataView(new ArrayBuffer(46));
      cd.setUint32(0, 0x02014b50, true);
      cd.setUint16(4, 20, true);
      cd.setUint16(6, 20, true);
      cd.setUint16(8, 0x0800, true);
      cd.setUint16(10, 8, true);
      cd.setUint16(12, hora, true);
      cd.setUint16(14, data, true);
      cd.setUint32(16, crc, true);
      cd.setUint32(20, comprimido.length, true);
      cd.setUint32(24, dados.length, true);
      cd.setUint16(28, nomeBytes.length, true);
      cd.setUint32(42, posicao, true);
      central.push(new Uint8Array(cd.buffer), nomeBytes);
      posicao += 30 + nomeBytes.length + comprimido.length;
    }
    const tamanhoCentral = central.reduce((s, b) => s + b.length, 0);
    const fim = new DataView(new ArrayBuffer(22));
    fim.setUint32(0, 0x06054b50, true);
    fim.setUint16(8, arquivos.length, true);
    fim.setUint16(10, arquivos.length, true);
    fim.setUint32(12, tamanhoCentral, true);
    fim.setUint32(16, posicao, true);
    const tudo = [...partes, ...central, new Uint8Array(fim.buffer)];
    const saida = new Uint8Array(tudo.reduce((s, b) => s + b.length, 0));
    let o = 0;
    for (const b of tudo) { saida.set(b, o); o += b.length; }
    return saida;
  }

  // ---------------------------------------------------------------- cores
  function normalizar(cor) {
    let t = String(cor).trim().replace(/^#+/, "").toUpperCase();
    if (t.length === 3) t = t.split("").map((c) => c + c).join("");
    if (!(t.length === 6 || t.length === 8) || /[^0-9A-F]/.test(t)) throw new Error(`cor inválida: ${cor}`);
    return "#" + t.slice(0, 6);
  }
  function rgb(cor) {
    const t = normalizar(cor).slice(1);
    return [parseInt(t.slice(0, 2), 16), parseInt(t.slice(2, 4), 16), parseInt(t.slice(4, 6), 16)];
  }
  const cacheLab = new Map();
  function lab(cor) {
    if (cacheLab.has(cor)) return cacheLab.get(cor);
    const linear = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
    const [r, g, b] = rgb(cor).map(linear);
    const x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047;
    const y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    const z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883;
    const f = (t) => (t > 0.008856 ? t ** (1 / 3) : 7.787 * t + 16 / 116);
    const fx = f(x), fy = f(y), fz = f(z);
    const v = [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
    cacheLab.set(cor, v);
    return v;
  }
  /** CIEDE2000, igual ao cores.delta_e do Python. */
  function deltaE(cor1, cor2) {
    const [l1, a1, b1] = lab(cor1);
    const [l2, a2, b2] = lab(cor2);
    const c1 = Math.hypot(a1, b1), c2 = Math.hypot(a2, b2);
    const cm = (c1 + c2) / 2;
    const g = 0.5 * (1 - Math.sqrt(cm ** 7 / (cm ** 7 + 25 ** 7)));
    const a1l = a1 * (1 + g), a2l = a2 * (1 + g);
    const c1l = Math.hypot(a1l, b1), c2l = Math.hypot(a2l, b2);
    const h1 = mod(graus(Math.atan2(b1, a1l)), 360);
    const h2 = mod(graus(Math.atan2(b2, a2l)), 360);
    const dl = l2 - l1, dc = c2l - c1l;
    let dh;
    if (c1l * c2l === 0) dh = 0;
    else if (Math.abs(h2 - h1) <= 180) dh = h2 - h1;
    else if (h2 - h1 > 180) dh = h2 - h1 - 360;
    else dh = h2 - h1 + 360;
    const dhG = 2 * Math.sqrt(c1l * c2l) * Math.sin(rad(dh / 2));
    const lm = (l1 + l2) / 2, clm = (c1l + c2l) / 2;
    let hm;
    if (c1l * c2l === 0) hm = h1 + h2;
    else if (Math.abs(h1 - h2) <= 180) hm = (h1 + h2) / 2;
    else if (h1 + h2 < 360) hm = (h1 + h2 + 360) / 2;
    else hm = (h1 + h2 - 360) / 2;
    const t = 1 - 0.17 * Math.cos(rad(hm - 30)) + 0.24 * Math.cos(rad(2 * hm))
      + 0.32 * Math.cos(rad(3 * hm + 6)) - 0.2 * Math.cos(rad(4 * hm - 63));
    const sl = 1 + (0.015 * (lm - 50) ** 2) / Math.sqrt(20 + (lm - 50) ** 2);
    const sc = 1 + 0.045 * clm;
    const sh = 1 + 0.015 * clm * t;
    const rt = -2 * Math.sqrt(clm ** 7 / (clm ** 7 + 25 ** 7)) * Math.sin(rad(60 * Math.exp(-(((hm - 275) / 25) ** 2))));
    return Math.sqrt((dl / sl) ** 2 + (dc / sc) ** 2 + (dhG / sh) ** 2 + rt * (dc / sc) * (dhG / sh));
  }
  function qualidade(d) { return d < 12 ? "boa" : d < 25 ? "aproximada" : "ruim"; }
  const NOMES = [
    ["#FFFFFF", "branco"], ["#000000", "preto"], ["#808080", "cinza"], ["#C0C0C0", "prata"],
    ["#FF0000", "vermelho"], ["#8B0000", "vinho"], ["#FFA500", "laranja"], ["#FFFF00", "amarelo"],
    ["#FFD700", "dourado"], ["#008000", "verde"], ["#90EE90", "verde-claro"], ["#006400", "verde-escuro"],
    ["#0000FF", "azul"], ["#1E78C8", "azul"], ["#87CEEB", "azul-claro"], ["#000080", "azul-marinho"],
    ["#00FFFF", "ciano"], ["#800080", "roxo"], ["#EE82EE", "lilás"], ["#FFC0CB", "rosa"],
    ["#FF00FF", "magenta"], ["#8B4513", "marrom"], ["#D2B48C", "bege"], ["#F5DEB3", "pele"],
  ];
  function nomeDaCor(cor) {
    let melhor = null, menor = Infinity;
    for (const [hex, nome] of NOMES) {
      const d = deltaE(cor, hex);
      if (d < menor) { menor = d; melhor = nome; }
    }
    return melhor;
  }

  // ---------------------------------------------------------------- pintura
  const HEX = "0123456789ABCDEF";
  function decodificar(texto) {
    const dados = [];
    for (let i = texto.length - 1; i >= 0; i--) {
      const v = parseInt(texto[i], 16);
      if (Number.isNaN(v)) throw new Error(`pintura inválida: ${texto}`);
      dados.push(v);
    }
    const nos = [];
    let pos = 0, pendentes = 1;
    while (pendentes) {
      if (pos >= dados.length) throw new Error(`pintura terminou antes da hora: ${texto}`);
      const codigo = dados[pos++];
      pendentes--;
      const lados = codigo & 3;
      if (lados) { nos.push([0, codigo]); pendentes += lados + 1; continue; }
      let estado = codigo >> 2;
      if (estado === 3) {
        if (pos >= dados.length) throw new Error(`pintura incompleta: ${texto}`);
        const extra = dados[pos++];
        if (extra === 15) {
          if (pos >= dados.length) throw new Error(`pintura incompleta: ${texto}`);
          estado = dados[pos++] + 18;
        } else estado = extra + 3;
      }
      nos.push([1, estado]);
    }
    for (let i = pos; i < dados.length; i++) if (dados[i]) throw new Error(`sobraram dados na pintura: ${texto}`);
    return nos;
  }
  function codificar(nos) {
    const dados = [];
    for (const [folha, v] of nos) {
      if (!folha) dados.push(v);
      else if (v < 3) dados.push(v << 2);
      else if (v < 18) dados.push(12, v - 3);
      else dados.push(12, 15, v - 18);
    }
    let s = "";
    for (let i = dados.length - 1; i >= 0; i--) s += HEX[dados[i]];
    return s;
  }
  function estados(texto, contagem) {
    for (const [folha, v] of decodificar(texto)) if (folha) contagem.set(v, (contagem.get(v) || 0) + 1);
  }
  function remapearPintura(texto, mapa) {
    return codificar(decodificar(texto).map(([folha, v]) => [folha, folha && v && mapa[v] !== undefined ? mapa[v] : v]));
  }

  // ---------------------------------------------------------------- purga
  function rgbParaHsv(r, g, b) { // colorsys.rgb_to_hsv
    const maxc = Math.max(r, g, b), minc = Math.min(r, g, b);
    const v = maxc;
    if (minc === maxc) return [0, 0, v];
    const s = (maxc - minc) / maxc;
    const rc = (maxc - r) / (maxc - minc), gc = (maxc - g) / (maxc - minc), bc = (maxc - b) / (maxc - minc);
    let h;
    if (r === maxc) h = bc - gc;
    else if (g === maxc) h = 2 + rc - bc;
    else h = 4 + gc - rc;
    return [mod(h / 6, 1), s, v];
  }
  function formulaOrca(de, para) {
    const [r1, g1, b1] = rgb(de).map((c) => c / 255);
    const [r2, g2, b2] = rgb(para).map((c) => c / 255);
    const [h1, s1, v1] = rgbParaHsv(r1, g1, b1);
    const [h2, s2, v2] = rgbParaHsv(r2, g2, b2);
    const ponto = (h, s, v) => [Math.cos(2 * Math.PI * h) * s * v, Math.sin(2 * Math.PI * h) * s * v];
    const p1 = ponto(h1, s1, v1), p2 = ponto(h2, s2, v2);
    let hs = Math.min(1.2, Math.hypot(p1[0] - p2[0], p1[1] - p2[1]));
    const luzDe = 0.3 * r1 + 0.59 * g1 + 0.11 * b1;
    const luzPara = 0.3 * r2 + 0.59 * g2 + 0.11 * b2;
    let purgaLuz;
    if (luzPara >= luzDe) purgaLuz = (luzPara - luzDe) ** 0.7 * 560;
    else { purgaLuz = (luzDe - luzPara) * 80; hs = Math.min(0.67 * v2 + 0.33 * v1, hs); }
    const purgaHs = 230 * hs;
    return Math.max(Math.sqrt(purgaHs ** 2 + purgaLuz ** 2 + purgaHs * purgaLuz), 60);
  }
  const NIVEIS = { economia: 0.85, normal: 1.0, caprichado: 1.25 };
  const par = (de, para) => `${normalizar(de)}>${normalizar(para)}`;

  /** Pares que o próprio Anycubic Slicer Next calculou no projeto-molde (valores medidos). */
  function aprenderPurga(config, assinatura) {
    const base = {};
    if (!assinatura.includes("X-ACNext") || assinatura.includes("X-Conversor3mf")) return base;
    if (!String(config.printer_model || "").startsWith("Anycubic")) return base;
    const lista = config.filament_colour || [];
    const matriz = config.flush_volumes_matrix || [];
    const n = lista.length;
    if (n < 2 || matriz.length !== n * n) return base;
    const vistos = new Map();
    for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
      const v = parseFloat(matriz[i * n + j]);
      if (i !== j && v > 0) {
        const k = par(lista[i], lista[j]);
        if (!vistos.has(k)) vistos.set(k, new Map());
        const c = vistos.get(k), r = roundPy(v);
        c.set(r, (c.get(r) || 0) + 1);
      }
    }
    for (const [k, c] of vistos) {
      let melhor = null, maior = -1;
      for (const [v, q] of c) if (q > maior) { maior = q; melhor = v; }
      base[k] = melhor;
    }
    return base;
  }
  function calcularMatriz(lista, purga, volumeBico) {
    const n = lista.length, saida = [];
    for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
      if (i === j) { saida.push("0"); continue; }
      const k = par(lista[i], lista[j]);
      const base = k in purga.base ? Number(purga.base[k]) : formulaOrca(lista[i], lista[j]) + volumeBico;
      saida.push(String(roundPy(base * (purga.ajustes[k] ?? 1) * purga.geral)));
    }
    return saida;
  }
  function volumeBico(config) {
    const v = parseFloat((config.nozzle_volume || ["79"])[0]);
    return Number.isFinite(v) ? v : 79;
  }

  // ---------------------------------------------------------------- projeto
  const CHAVES_FUNCAO = ["wall_filament", "sparse_infill_filament", "solid_infill_filament",
    "support_filament", "support_interface_filament"];
  const RE_PINTURA = /(paint_color|slic3rpe:mmu_segmentation)="([0-9A-Fa-f]*)"/g;
  const blocos = (texto, tag) => texto.match(new RegExp(`<${tag}\\b.*?</${tag}>`, "gs")) || [];
  const meta = (bloco, chave) => [...bloco.matchAll(new RegExp(`<metadata key="${chave}" value="([^"]*)"`, "g"))].map((m) => m[1]);

  function lista(config, chave, n, padrao) {
    let v = config[chave] || [];
    if (typeof v === "string") v = [v];
    return Array.from({ length: n }, (_, i) => (i < v.length ? v[i] : padrao));
  }

  function posicoesPorPlaca(modelSettings) {
    const placaDe = new Map();
    for (const bloco of modelSettings.match(/<plate>.*?<\/plate>/gs) || []) {
      const numero = parseInt(bloco.match(/plater_id" value="(\d+)"/)[1], 10);
      for (const inst of bloco.match(/<model_instance>.*?<\/model_instance>/gs) || []) {
        const obj = inst.match(/object_id" value="(\d+)"/)[1];
        const i = parseInt(inst.match(/instance_id" value="(\d+)"/)[1], 10);
        placaDe.set(`${obj}:${i}`, numero);
      }
    }
    return placaDe;
  }

  /** Lê o projeto 3MF (Bambu Studio, OrcaSlicer, Anycubic Slicer Next). */
  async function lerProjeto(bytes, nomeArquivo = "modelo.3mf") {
    const zip = abrirZip(bytes);
    if (!zip.tem("Metadata/project_settings.config")) {
      throw new ArquivoInvalido("Este 3MF não tem configurações de projeto (é só a malha). Abra no slicer, dê as cores e salve como projeto antes de converter.");
    }
    const config = JSON.parse(await zip.texto("Metadata/project_settings.config"));
    const modelSettings = zip.tem("Metadata/model_settings.config") ? await zip.texto("Metadata/model_settings.config") : "";
    const principal = await zip.texto("3D/3dmodel.model");
    const app = principal.match(/<metadata name="Application">([^<]*)</);

    const coresHex = lista(config, "filament_colour", (config.filament_colour || [1]).length, "#FFFFFF");
    const n = coresHex.length;
    const tipos = lista(config, "filament_type", n, "PLA");
    const perfis = lista(config, "filament_settings_id", n, "");
    const filamentos = coresHex.map((c, i) => ({ numero: i + 1, cor: normalizar(c || "#FFFFFF"), tipo: tipos[i], perfil: perfis[i] }));
    const uso = new Map();
    const u = (k) => {
      if (!uso.has(k)) uso.set(k, { pecas: 0, triangulos: 0, trocasDeCamada: 0, funcoes: [], placas: new Set() });
      return uso.get(k);
    };

    const placas = new Map();
    const placaDoObjeto = new Map();
    const pdo = (o) => { if (!placaDoObjeto.has(o)) placaDoObjeto.set(o, new Set()); return placaDoObjeto.get(o); };
    for (const bloco of blocos(modelSettings, "plate")) {
      const numero = parseInt((meta(bloco, "plater_id")[0]) || "1", 10);
      const objetos = meta(bloco, "object_id");
      placas.set(numero, objetos);
      for (const o of objetos) pdo(o).add(numero);
    }

    const objetosMs = blocos(modelSettings, "object");
    for (const bloco of objetosMs) {
      const obj = bloco.match(/<object id="(\d+)"/)[1];
      for (const v of meta(bloco, "extruder")) {
        if (ehDigito(v) && +v > 0) { const x = u(+v); x.pecas++; for (const p of pdo(obj)) x.placas.add(p); }
      }
      for (const chave of CHAVES_FUNCAO) for (const v of meta(bloco, chave)) {
        if (ehDigito(v) && +v > 0) u(+v).funcoes.push(`${chave} (objeto)`);
      }
    }

    const objetosDoArquivo = new Map();
    for (const m of principal.matchAll(/<object\b[^>]*?\bid="(\d+)"(.*?)<\/object>/gs)) {
      for (const c of m[2].matchAll(/<component\b[^>]*?p:path="([^"]+)"/g)) {
        const k = c[1].replace(/^\/+/, "");
        if (!objetosDoArquivo.has(k)) objetosDoArquivo.set(k, new Set());
        objetosDoArquivo.get(k).add(m[1]);
      }
    }
    const textos = new Map([["3D/3dmodel.model", principal]]);
    for (const nome of zip.nomes) {
      if (!(nome.startsWith("3D/") && nome.endsWith(".model"))) continue;
      const texto = textos.get(nome) ?? (await zip.texto(nome));
      const contagem = new Map();
      const vistos = new Map();
      for (const m of texto.matchAll(RE_PINTURA)) {
        if (!m[2]) continue;
        vistos.set(m[2], (vistos.get(m[2]) || 0) + 1);
      }
      for (const [valor, vezes] of vistos) {
        const c = new Map();
        estados(valor, c);
        for (const [e, q] of c) contagem.set(e, (contagem.get(e) || 0) + q * vezes);
      }
      const placasDoArquivo = new Set();
      for (const o of objetosDoArquivo.get(nome) || []) for (const p of pdo(o)) placasDoArquivo.add(p);
      for (const [e, q] of contagem) if (e) { const x = u(e); x.triangulos += q; for (const p of placasDoArquivo) x.placas.add(p); }
    }

    if (zip.tem("Metadata/custom_gcode_per_layer.xml")) {
      const xml = await zip.texto("Metadata/custom_gcode_per_layer.xml");
      for (const bloco of blocos(xml, "plate")) {
        const placa = bloco.match(/<plate_info id="(\d+)"/);
        for (const m of bloco.matchAll(/<layer\b[^>]*?type="(\d+)"[^>]*?extruder="(\d+)"/g)) {
          if ((m[1] === "0" || m[1] === "2") && +m[2] > 0) {
            const x = u(+m[2]); x.trocasDeCamada++;
            if (placa) x.placas.add(+placa[1]);
          }
        }
      }
    }

    const semFilamento = !objetosMs.length || objetosMs.some((b) => !meta(b, "extruder").some((v) => ehDigito(v) && +v > 0));
    const comSuporte = ["1", "true"].includes(String(config.enable_support ?? "0").toLowerCase())
      || objetosMs.some((b) => meta(b, "enable_support").some((v) => ["1", "true"].includes(v.toLowerCase())));
    for (const chave of CHAVES_FUNCAO) {
      const v = String(config[chave] ?? "0");
      if (!(chave.startsWith("support") ? comSuporte : semFilamento)) continue;
      if (ehDigito(v) && +v > 0) u(+v).funcoes.push(chave);
    }
    const fatiado = zip.nomes.some((x) => /^Metadata\/plate_\d+\.gcode$/.test(x));

    for (const numero of uso.keys()) {
      if (numero > n) filamentos.push({ numero, cor: "#808080", tipo: "PLA", perfil: "" });
    }
    filamentos.sort((a, b) => a.numero - b.numero);
    for (const f of filamentos) u(f.numero);
    const usado = (x) => !!(x.pecas || x.triangulos || x.trocasDeCamada || x.funcoes.length);
    return {
      nomeArquivo, bytes, zip, aplicativo: app ? app[1] : "?", config, modelSettings, filamentos, uso, placas, fatiado,
      get impressora() { return config.printer_model || config.printer_settings_id || "?"; },
      get usados() { return filamentos.filter((f) => usado(uso.get(f.numero))).map((f) => f.numero); },
      usado: (numero) => usado(uso.get(numero)),
    };
  }

  // ---------------------------------------------------------------- molde do ACE
  /** Lê o projeto salvo pelo Anycubic Slicer Next com o ACE sincronizado. */
  async function lerMolde(bytes, nomeArquivo = "molde.3mf") {
    const zip = abrirZip(bytes);
    if (!zip.tem("Metadata/project_settings.config")) throw new ArquivoInvalido("Esse arquivo não é um projeto salvo pelo slicer.");
    const config = JSON.parse(await zip.texto("Metadata/project_settings.config"));
    const principal = await zip.texto("3D/3dmodel.model");
    const assinatura = zip.tem("Metadata/slice_info.config") ? await zip.texto("Metadata/slice_info.config") : "";
    if (!String(config.printer_model || "").startsWith("Anycubic")) {
      throw new ArquivoInvalido(`Esse projeto é para ${config.printer_model || "outra impressora"}. Preciso de um projeto salvo no Anycubic Slicer Next com a Kobra X selecionada.`);
    }
    const dif = config.different_settings_to_system || [];
    if (dif.length && dif[dif.length - 1]) {
      throw new ArquivoInvalido("O perfil da impressora nesse projeto foi modificado. Salve um projeto usando o perfil de fábrica da impressora.");
    }
    if (zip.nomes.some((x) => /^Metadata\/machine_settings_\d+\.config$/.test(x))) {
      throw new ArquivoInvalido("Esse projeto traz um perfil de impressora personalizado embutido. Use um projeto com o perfil de fábrica.");
    }
    const app = principal.match(/<metadata name="Application">([^<]*)</);
    config._aplicativo = app ? app[1] : `BambuStudio-${config.version || "2.0.0.3"}`;
    const n = (config.filament_colour || []).length;
    if (!n) throw new ArquivoInvalido("Esse projeto não tem filamentos.");
    const slots = Array.from({ length: n }, (_, i) => ({
      slot: i + 1,
      cor: normalizar(config.filament_colour[i]),
      tipo: config.filament_type[i],
      nome: nomeDaCor(config.filament_colour[i]),
      perfil: config.filament_settings_id[i],
    }));
    return { molde: config, slots, origem: nomeArquivo, purga: { base: aprenderPurga(config, assinatura), ajustes: {}, geral: 1.0 } };
  }

  function aplicarSlots(config, ace, chavesFilamento) {
    const chaves = new Set(chavesFilamento);
    const n = ace.slots.length;
    const tiposMolde = [...(config.filament_type || [])];
    const original = {};
    for (const [k, v] of Object.entries(config)) if (chaves.has(k) && Array.isArray(v) && v.length === n) original[k] = [...v];
    ace.slots.forEach((slot, i) => {
      if (i < tiposMolde.length && tiposMolde[i] !== slot.tipo) {
        const fonte = tiposMolde.indexOf(slot.tipo);
        if (fonte < 0) throw new Error(`o molde não tem o tipo ${slot.tipo}`);
        for (const [k, valores] of Object.entries(original)) config[k][i] = valores[fonte];
      }
      config.filament_colour[i] = slot.cor;
      if (config.filament_colour_info && i < config.filament_colour_info.length) config.filament_colour_info[i] = slot.cor;
    });
  }

  // ---------------------------------------------------------------- planejamento
  const SEMELHANTES = 3.0;
  const familia = (tipo) => (String(tipo).trim().toUpperCase() || "PLA").split(/[-+ ]/)[0];
  const custo = (cor, tipo, slot) => deltaE(cor, slot.cor) + (familia(tipo) !== familia(slot.tipo) ? 8 : 0);

  function planejar(projeto, ace, manual = {}) {
    manual = Object.fromEntries(Object.entries(manual).map(([k, v]) => [+k, +v]));
    const slots = new Map(ace.slots.map((s) => [s.slot, s]));
    const numerosSlots = [...slots.keys()];
    for (const [o, d] of Object.entries(manual)) {
      if (!slots.has(d)) throw new Error(`slot ${d} não existe`);
      if (!projeto.filamentos.some((f) => f.numero === +o)) throw new Error(`o projeto não tem filamento ${o}`);
    }
    const fil = new Map(projeto.filamentos.map((f) => [f.numero, f]));
    const usados = projeto.usados.filter((n) => !(n in manual));
    const grupos = [];
    for (const n of usados) {
      const g = grupos.find((gr) => deltaE(fil.get(gr[0]).cor, fil.get(n).cor) < SEMELHANTES && familia(fil.get(gr[0]).tipo) === familia(fil.get(n).tipo));
      if (g) g.push(n); else grupos.push([n]);
    }
    const escolha = new Map();
    const valoresManuais = new Set(Object.values(manual));
    const livres = numerosSlots.filter((s) => !valoresManuais.has(s));
    const maisCoresQueSlots = grupos.length > livres.length;
    const maisPerto = (f) => {
      let melhor = null, menor = Infinity;
      for (const s of numerosSlots) { const c = custo(f.cor, f.tipo, slots.get(s)); if (c < menor) { menor = c; melhor = s; } }
      return melhor;
    };
    if (grupos.length && !maisCoresQueSlots) {
      let melhor = null, menor = Infinity;
      for (const comb of permutacoes(livres, grupos.length)) {
        let c = 0;
        for (let i = 0; i < grupos.length; i++) { const f = fil.get(grupos[i][0]); c += custo(f.cor, f.tipo, slots.get(comb[i])); }
        if (c < menor) { menor = c; melhor = comb; }
      }
      grupos.forEach((g, i) => escolha.set(g[0], melhor[i]));
    } else {
      for (const g of grupos) escolha.set(g[0], maisPerto(fil.get(g[0])));
    }

    const associacoes = projeto.filamentos.map((f) => {
      const usado = projeto.usado(f.numero);
      let slot, motivo;
      if (f.numero in manual) { slot = manual[f.numero]; motivo = "manual"; }
      else if (!usado) { slot = maisPerto(f); motivo = "sem uso"; }
      else {
        const g = grupos.find((gr) => gr.includes(f.numero));
        slot = escolha.get(g[0]);
        motivo = g[0] === f.numero ? "automatico" : `mesma cor do filamento ${g[0]}`;
      }
      const destino = slots.get(slot);
      const diferenca = deltaE(f.cor, destino.cor);
      return {
        filamento: f.numero, cor: f.cor, nome_da_cor: nomeDaCor(f.cor), tipo: f.tipo, usado, slot,
        cor_do_slot: destino.cor, nome_do_slot: destino.nome, tipo_do_slot: destino.tipo,
        diferenca: Math.round(diferenca * 10) / 10, qualidade: qualidade(diferenca), escolhido_por: motivo,
      };
    });

    const avisos = [];
    const cores_por_placa = {};
    const usadas = associacoes.filter((a) => a.usado);
    for (const a of usadas) {
      for (const placa of [...projeto.uso.get(a.filamento).placas].sort((x, y) => x - y)) {
        (cores_por_placa[placa] = cores_por_placa[placa] || []).push(`filamento ${a.filamento} (${a.nome_da_cor}) -> slot ${a.slot} (${a.nome_do_slot})`);
      }
    }
    const coresNaPlaca = new Map();
    for (const a of usadas) for (const p of projeto.uso.get(a.filamento).placas) {
      if (!coresNaPlaca.has(p)) coresNaPlaca.set(p, new Set());
      coresNaPlaca.get(p).add(a.cor);
    }
    const nCores = new Set(usadas.map((a) => a.cor)).size;
    if (maisCoresQueSlots && !Object.keys(manual).length) {
      const cabePorPlaca = coresNaPlaca.size && [...coresNaPlaca.values()].every((c) => c.size <= ace.slots.length);
      avisos.push(`O modelo tem ${grupos.length} cores e o ACE tem ${ace.slots.length} slots: as cores mais parecidas foram juntadas no mesmo slot.`
        + (cabePorPlaca ? " Cada placa sozinha cabe no ACE: imprima placa a placa trocando os carretéis e escolha o slot de cada cor à mão." : ""));
    } else if (nCores > ace.slots.length && coresNaPlaca.size && [...coresNaPlaca.values()].every((c) => c.size <= ace.slots.length)) {
      avisos.push("O projeto tem mais cores que o ACE, mas cada placa sozinha cabe. Para não juntar cores, imprima placa a placa trocando os carretéis e escolha o slot de cada cor à mão.");
    }
    for (const a of usadas) {
      if (a.qualidade === "ruim") {
        avisos.push(`Nenhum slot tem cor parecida com o filamento ${a.filamento} (${a.nome_da_cor} ${a.cor}). Ele vai sair no slot ${a.slot} (${a.nome_do_slot} ${a.cor_do_slot}). Troque o carretel do slot ${a.slot} ou escolha outro slot.`);
      }
      if (familia(a.tipo) !== familia(a.tipo_do_slot)) {
        avisos.push(`O filamento ${a.filamento} é ${a.tipo} no modelo e vai sair em ${a.tipo_do_slot} (slot ${a.slot}).`);
      }
    }
    const porSlot = new Map();
    for (const a of usadas) { if (!porSlot.has(a.slot)) porSlot.set(a.slot, []); porSlot.get(a.slot).push(a); }
    for (const [slot, l] of [...porSlot.entries()].sort((x, y) => x[0] - y[0])) {
      if (new Set(l.map((a) => a.cor)).size > 1) {
        avisos.push(`As cores ${l.map((a) => `${a.nome_da_cor} (${a.filamento})`).join(", ")} vão sair todas no slot ${slot}: o modelo tem mais cores que o ACE.`);
      }
    }
    const familias = [...new Set(usadas.map((a) => familia(a.tipo_do_slot)))].sort();
    if (familias.length > 1) {
      avisos.push(`A impressão mistura ${familias.join(" e ")}. Esses materiais grudam mal entre si; prefira slots do mesmo tipo quando as cores ficarem na mesma peça.`);
    }
    const trocas = usadas.reduce((s, a) => s + projeto.uso.get(a.filamento).trocasDeCamada, 0);
    if (trocas) {
      const soAltura = usadas.filter((a) => { const x = projeto.uso.get(a.filamento); return x.trocasDeCamada && !x.pecas && !x.triangulos; });
      avisos.push(`Este modelo muda de cor por altura (${trocas} troca${trocas !== 1 ? "s" : ""} em alturas fixas). Na tela Preparar do slicer ele aparece com menos cores (às vezes uma só); as cores por altura só aparecem na Pré-visualização depois de fatiar. Não é preciso recolorir as peças à mão.`
        + (soAltura.length ? (soAltura.length === 1 ? " A cor " : " As cores ") + soAltura.map((a) => `${a.nome_da_cor} (slot ${a.slot})`).join(", ") + (soAltura.length === 1 ? " só existe" : " só existem") + " nessas trocas por altura." : ""));
    }
    const ordenado = {};
    for (const k of Object.keys(cores_por_placa).map(Number).sort((x, y) => x - y)) ordenado[k] = cores_por_placa[k];
    return { associacoes, avisos, cores_por_placa: ordenado, mapa: Object.fromEntries(associacoes.map((a) => [a.filamento, a.slot])) };
  }

  // ---------------------------------------------------------------- conversão
  const CHAVES_DO_MODELO = [
    "layer_height", "initial_layer_print_height", "wall_loops", "top_shell_layers",
    "bottom_shell_layers", "top_shell_thickness", "bottom_shell_thickness",
    "sparse_infill_density", "sparse_infill_pattern", "top_surface_pattern",
    "bottom_surface_pattern", "internal_solid_infill_pattern", "infill_direction",
    "enable_support", "support_type", "support_style", "support_threshold_angle",
    "support_on_build_plate_only", "support_critical_regions_only",
    "support_remove_small_overhang", "support_top_z_distance", "support_bottom_z_distance",
    "support_interface_top_layers", "support_interface_bottom_layers",
    "support_interface_spacing", "support_base_pattern", "support_base_pattern_spacing",
    "support_object_xy_distance", "support_interface_pattern", "tree_support_branch_angle",
    "tree_support_branch_diameter", "tree_support_wall_count", "independent_support_layer_height",
    "raft_layers", "brim_type", "brim_width", "brim_object_gap", "skirt_loops",
    "seam_position", "ironing_type", "ironing_flow", "ironing_spacing", "ironing_pattern",
    "fuzzy_skin", "fuzzy_skin_thickness", "fuzzy_skin_point_distance", "only_one_wall_top",
    "only_one_wall_first_layer", "wall_generator", "wall_sequence", "detect_thin_wall",
    "print_sequence", "spiral_mode", "xy_hole_compensation", "xy_contour_compensation",
    "elefant_foot_compensation", "interface_shells", "flush_into_infill",
    "flush_into_objects", "flush_into_support", "reduce_crossing_wall",
  ];
  const DESCARTAR = /^Metadata\/(plate_\d+\.json|plate_\d+\.gcode(\.md5)?|filament_sequence\.json|(machine|filament|process)_settings_\d+\.config|slice_info\.config)$/;
  const ESPACAMENTO_PLACAS = { "Anycubic Kobra X": [314.4, 328.8] };

  function area(config) {
    const pts = (config.printable_area || ["0x0", "256x256"]).map((p) => p.split("x").map(Number));
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  }
  function espacamento(config) {
    const m = ESPACAMENTO_PLACAS[config.printer_model || ""];
    if (m) return m;
    const [x0, y0, x1, y1] = area(config);
    return [(x1 - x0) * 1.2, (y1 - y0) * 1.2];
  }
  function colunas(q) {
    const raizQ = Math.sqrt(q), arred = roundPy(raizQ);
    return raizQ > arred ? arred + 1 : Math.max(arred, 1);
  }
  const mesmoTipo = (a, b) => (Array.isArray(a) ? Array.isArray(b) : !Array.isArray(b) && typeof a === typeof b
    && (typeof a !== "number" || Number.isInteger(a) === Number.isInteger(b)));
  const igual = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  function montarConfig(projeto, ace, mapa, chavesFilamento) {
    const config = JSON.parse(JSON.stringify(ace.molde));
    delete config._aplicativo;
    aplicarSlots(config, ace, chavesFilamento);
    const lc = (config.filament_colour || []).map(normalizar);
    if (lc.length >= 2) config.flush_volumes_matrix = calcularMatriz(lc, ace.purga, volumeBico(config));
    const fonte = projeto.config;
    const nome = config.print_settings_id || "";
    const alteradas = {};
    for (const chave of CHAVES_DO_MODELO) {
      if (chave in fonte && chave in config && mesmoTipo(fonte[chave], config[chave]) && !igual(fonte[chave], config[chave])) {
        alteradas[chave] = fonte[chave];
        config[chave] = fonte[chave];
      }
    }
    for (const chave of CHAVES_FUNCAO) {
      const v = String(fonte[chave] ?? "0");
      if (chave in config && ehDigito(v)) {
        const novo = +v ? String(mapa[+v] ?? 0) : "0";
        if (novo !== String(config[chave])) alteradas[chave] = novo;
        config[chave] = novo;
      }
    }
    const dif = config.different_settings_to_system;
    if (Array.isArray(dif) && dif.length) dif[0] = Object.keys(alteradas).sort().join(";");
    return { config, nome, alteradas };
  }

  function remapearModelSettings(texto, mapa, nSlots) {
    const chaves = ["extruder", ...CHAVES_FUNCAO].join("|");
    texto = texto.replace(new RegExp(`(<metadata key="(?:${chaves})" value=)"([^"]*)"`, "g"), (_, a, v) => {
      if (ehDigito(v) && +v > 0) v = String(mapa[+v] ?? 1);
      return `${a}"${v}"`;
    });
    texto = texto.replace(/(<metadata key="filament_maps" value=)"[^"]*"/g, (_, a) => `${a}"${Array(nSlots).fill("1").join(" ")}"`);
    texto = texto.replace(/\s*<metadata key="(?:filament_volume_maps|gcode_file)" value="[^"]*"\s*\/>/g, "");
    return texto;
  }

  function ajustarPrincipal(texto, projeto, config, aplicativo) {
    texto = texto.replace(/(<metadata name="Application">)[^<]*(<)/, (_, a, b) => `${a}${aplicativo}${b}`);
    if (projeto.impressora === config.printer_model) return texto;
    const placaDe = posicoesPorPlaca(projeto.modelSettings);
    const cols = colunas(Math.max(projeto.placas.size, 1));
    const [ax0, ay0, ax1, ay1] = area(projeto.config);
    const [bx0, by0, bx1, by1] = area(config);
    const [sxA, syA] = espacamento(projeto.config);
    const [sxN, syN] = espacamento(config);
    const dc = [(bx0 + bx1) / 2 - (ax0 + ax1) / 2, (by0 + by1) / 2 - (ay0 + ay1) / 2];
    const instancias = new Map();
    return texto.replace(/(<item\b[^>]*?objectid=")(\d+)("[^>]*?)transform="([^"]+)"/g, (todo, a, obj, c, tr) => {
      const inst = instancias.get(obj) || 0;
      instancias.set(obj, inst + 1);
      const indice = (placaDe.get(`${obj}:${inst}`) || 1) - 1;
      const linha = Math.floor(indice / cols), coluna = indice % cols;
      const nums = tr.trim().split(/\s+/);
      if (nums.length !== 12) return todo;
      let x = parseFloat(nums[9]), y = parseFloat(nums[10]);
      x += coluna * (sxN - sxA) + dc[0];
      y += -linha * (syN - syA) + dc[1];
      nums[9] = x.toFixed(6); nums[10] = y.toFixed(6);
      return `${a}${obj}${c}transform="${nums.join(" ")}"`;
    });
  }

  function remapearTrocas(xml, mapa, config) {
    const coresSlot = config.filament_colour || [];
    const pausa = config.machine_pause_gcode || "M600";
    return xml.replace(/<layer\b[^>]*\/>/g, (tag) => {
      const tipo = tag.match(/type="(\d+)"/);
      const ext = tag.match(/extruder="(\d+)"/);
      if (ext && +ext[1] > 0) {
        const novo = mapa[+ext[1]] ?? 1;
        tag = tag.replace(ext[0], `extruder="${novo}"`);
        if (tipo && (tipo[1] === "0" || tipo[1] === "2") && novo <= coresSlot.length) {
          tag = tag.replace(/color="[^"]*"/g, `color="${coresSlot[novo - 1]}"`);
        }
      }
      if (tipo && tipo[1] === "1") tag = tag.replace(/gcode="[^"]*"/g, `gcode="${pausa}"`);
      return tag;
    });
  }

  /** Converte o projeto. Devolve {bytes, nome, plano, avisos, alteradas, processo}. */
  async function converter(projeto, ace, chavesFilamento, mapaManual = {}) {
    const plano = planejar(projeto, ace, mapaManual);
    const mapa = plano.mapa;
    const { config, nome: processo, alteradas } = montarConfig(projeto, ace, mapa, chavesFilamento);
    const aplicativo = ace.molde._aplicativo || `BambuStudio-${config.version || "2.0.0.3"}`;
    const avisos = [...plano.avisos];
    if (projeto.fatiado) avisos.push("O arquivo original estava fatiado; o G-code dele foi descartado. Fatie de novo no slicer.");
    const [ax0, ay0, ax1, ay1] = area(projeto.config);
    const [bx0, by0, bx1, by1] = area(config);
    if (ax1 - ax0 > bx1 - bx0 + 1 || ay1 - ay0 > by1 - by0 + 1) {
      avisos.push(`A mesa original (${(ax1 - ax0).toFixed(0)}x${(ay1 - ay0).toFixed(0)} mm) é maior que a da impressora (${(bx1 - bx0).toFixed(0)}x${(by1 - by0).toFixed(0)} mm). Confira se as peças cabem em cada placa.`);
    }
    const cache = new Map();
    const novaPintura = (_, attr, valor) => {
      if (!cache.has(valor)) cache.set(valor, valor ? remapearPintura(valor, mapa) : valor);
      return `${attr}="${cache.get(valor)}"`;
    };
    const saida = [];
    const zip = projeto.zip;
    for (const nome of zip.nomes) {
      if (DESCARTAR.test(nome)) continue;
      let dados = await zip.ler(nome);
      if (nome === "Metadata/project_settings.config") {
        dados = paraUtf8.encode(JSON.stringify(config, null, 4));
      } else if (nome === "Metadata/model_settings.config") {
        dados = paraUtf8.encode(remapearModelSettings(utf8.decode(dados), mapa, ace.slots.length));
      } else if (nome === "Metadata/custom_gcode_per_layer.xml") {
        dados = paraUtf8.encode(remapearTrocas(utf8.decode(dados), mapa, config));
      } else if (nome.startsWith("3D/") && nome.endsWith(".model")) {
        let texto = utf8.decode(dados);
        if (nome === "3D/3dmodel.model") texto = ajustarPrincipal(texto, projeto, config, aplicativo);
        texto = texto.replace(RE_PINTURA, novaPintura);
        dados = paraUtf8.encode(texto);
      } else {
        dados = new Uint8Array(dados); // cópia: o zip de saída não pode apontar para o buffer de entrada
      }
      saida.push({ nome, dados });
    }
    const versao = config.version || "2.0.0.3";
    saida.push({
      nome: "Metadata/slice_info.config",
      dados: paraUtf8.encode('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <header>\n'
        + '    <header_item key="X-ACNext-Client-Type" value="slicer"/>\n'
        + `    <header_item key="X-ACNext-Client-Version" value="${versao}"/>\n`
        + '    <header_item key="X-Conversor3mf" value="1"/>\n'
        + "  </header>\n</config>\n"),
    });
    const base = projeto.nomeArquivo.replace(/\.3mf$/i, "");
    return { bytes: await gravarZip(saida), nome: `${base}_KobraX.3mf`, plano, avisos, alteradas, processo };
  }

  const api = {
    abrirZip, gravarZip, crc32, normalizar, deltaE, nomeDaCor, qualidade, decodificar, codificar,
    remapearPintura, formulaOrca, calcularMatriz, aprenderPurga, NIVEIS, lerProjeto, lerMolde,
    planejar, converter, familia, roundPy, ArquivoInvalido,
  };
  raiz.Conversor3mf = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
