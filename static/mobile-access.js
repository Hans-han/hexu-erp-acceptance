// QR version 3-L, byte mode. One block of 55 data bytes + 15 parity bytes.
function codewords(bytes) {
  const data = [0x40 | (bytes.length >> 4)];
  let carry = bytes.length & 15;
  for (const byte of bytes) {
    data.push((carry << 4) | (byte >> 4));
    carry = byte & 15;
  }
  data.push(carry << 4); // zero terminator
  for (let i = 0; data.length < 55; i++) data.push(i % 2 ? 0x11 : 0xec);

  // Reed-Solomon over GF(256) with primitive polynomial 0x11d.
  function multiply(a, b) {
    let result = 0;
    while (b) {
      if (b & 1) result ^= a;
      b >>= 1;
      a = (a << 1) ^ (a & 128 ? 0x11d : 0);
    }
    return result;
  }
  const generator = [1];
  for (let i = 1, root = 1; i <= 15; i++, root = multiply(root, 2)) {
    generator.push(0);
    for (let j = i; j > 0; j--) generator[j] ^= multiply(generator[j - 1], root);
  }
  const remainder = data.concat(Array(15).fill(0));
  for (let i = 0; i < data.length; i++) {
    const lead = remainder[i];
    for (let j = 0; j <= 15; j++) remainder[i + j] ^= multiply(lead, generator[j]);
  }
  return data.concat(remainder.slice(-15));
}

function qrImage(title, address) {
  const bytes = new TextEncoder().encode(address);
  if (!address.startsWith('https://') || bytes.length > 53) return '';
  const words = codewords(bytes);
  const rows = Array.from({length:29}, () => Array(29));
  function marker(cx, cy, radius) {
    for (let y = Math.max(0, cy-radius); y <= Math.min(28, cy+radius); y++) {
      for (let x = Math.max(0, cx-radius); x <= Math.min(28, cx+radius); x++) {
        const d = Math.max(Math.abs(cx-x), Math.abs(cy-y));
        rows[y][x] = radius === 2 ? d !== 1 : d !== 2 && d !== 4;
      }
    }
  }
  marker(3, 3, 4); marker(25, 3, 4); marker(3, 25, 4); marker(22, 22, 2);
  for (let i = 8; i <= 20; i++) rows[6][i] = rows[i][6] = i % 2 === 0;
  // Both format copies: error correction L, mask 0, including BCH check bits.
  for (let i = 0; i < 15; i++) {
    const bit = Boolean(0x77c4 & (1 << i));
    if (i < 8) rows[i < 6 ? i : i+1][8] = rows[8][28-i] = bit;
    else rows[8][i === 8 ? 7 : 14-i] = rows[14+i][8] = bit;
  }
  rows[21][8] = true;
  let k = 0;
  for (let right = 28, up = true; right > 0; right -= 2, up = !up) {
    if (right === 6) right--; // skip timing column
    for (let step = 0; step < 29; step++) {
      const y = up ? 28-step : step;
      for (let x = right; x >= right-1; x--) {
        if (rows[y][x] !== undefined) continue;
        const bit = ((words[k >> 3] || 0) >> (7 - (k & 7))) & 1;
        rows[y][x] = Boolean(bit) !== ((x+y) % 2 === 0);
        k++;
      }
    }
  }
  let path = '';
  rows.forEach((row, y) => {
    row.forEach((dark, x) => { if (dark) path += `M${x} ${y}h1v1h-1z`; });
  });
  return `<svg role="img" aria-label="${title}二维码" viewBox="-4 -4 37 37"
    width="222" height="222" style="max-width:100%;height:auto;justify-self:center" shape-rendering="crispEdges">
    <rect x="-4" y="-4" width="37" height="37" fill="#fff"/>
    <path fill="#102b26" d="${path}"/></svg>`;
}

export function renderAccess(ui) {
  const {root} = ui;
  // Never copy query strings, account filters or credentials from the current URL.
  const address = new URL('/#board', location.origin).href;
  const title = ui.agentFeed ? '千川消耗看板' : '作业看板';
  const scan = qrImage(title, address);
  root.innerHTML = `<section class="panel" style="display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:18px 36px">
    ${scan}
    <div class="stack" style="flex:1 1 350px;min-width:0">
      <div><h2>${scan ? '扫码打开' : '在手机上打开'}${title}</h2>
        <p class="muted" style="margin-top:8px">${scan ? '用手机相机或微信扫一扫打开看板。' : '复制下方链接，在手机浏览器打开。'}首次访问请用自己的 ERP 账号登录。</p></div>
      <label>看板地址<input readonly type="url" autocomplete="off" spellcheck="false"></label>
      <div style="display:flex;gap:10px;flex-wrap:wrap">
        <button type="button" class="btn primary" style="min-height:44px">复制地址</button>
        <a class="btn" style="min-height:44px">在本机打开看板</a>
      </div>
      <p class="muted small" role="status">链接只含看板地址，不会同步本机登录状态。</p>
    </div>
  </section>
  <section class="panel" style="margin-top:16px">
    <h2>在微信或飞书中打开</h2>
    <p>复制地址，发到微信「文件传输助手」或飞书自己的会话，点开链接即可。若无法打开，请将地址粘贴到手机浏览器。</p>
    <p class="muted" style="margin-top:10px">${ui.feishuSSO === true
      ? '登录页也可选择「使用飞书登录」。'
      : '当前未启用飞书登录，请使用 ERP 账号和密码。'}</p>
  </section>`;
  const input = root.querySelector('input');
  input.value = address;
  root.querySelector('a').href = address;
  const status = root.querySelector('[role=status]');
  root.querySelector('button').onclick = async () => {
    try {
      await navigator.clipboard.writeText(address);
      status.textContent = '看板地址已复制，可在手机上打开。';
    } catch {
      input.focus();
      input.select();
      status.textContent = '浏览器未允许自动复制，请手动复制已选中的地址。';
    }
  };
}
