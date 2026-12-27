// Browser-only draft store for the online STEP preview. No server, no upload, no approval.
const names = ['opentorque', 'gearbox'];
const key = id => 'omnis.baiganinnaza.stark-studio.56549e1.web-demo.v1.' + id;
const clones = new Map();
const confirmed = data => JSON.parse(JSON.stringify(data));
async function initial(id) {
  if (!names.includes(id)) throw new Error('Неизвестный демонстрационный проект');
  if (!clones.has(id)) {
    const response = await fetch('./data/' + id + '.json', {cache: 'no-cache'});
    if (!response.ok) throw new Error('Не удалось загрузить предварительно рассчитанный пример');
    clones.set(id, await response.json());
  }
  return confirmed(clones.get(id));
}
async function current(id) {
  const base = await initial(id);
  const raw = localStorage.getItem(key(id));
  if (!raw) return base;
  const data = JSON.parse(raw);
  // Never mix draft state with geometry from a different build.
  if (data.modelDigest !== base.modelDigest) return base;
  return data;
}
function write(id, data, expected) {
  const actual = data.draftVersion ?? 0;
  if (expected != null && expected !== actual)
    throw Object.assign(new Error('Черновик изменён в другой вкладке'), {status:409});
  const next = {...data, draftVersion: actual + 1, updatedAt: new Date().toISOString()};
  try {localStorage.setItem(key(id),JSON.stringify(next));}
  catch (err) {throw new Error('Браузер не разрешает локальное сохранение либо память переполнена. Скачайте JSON черновика.');}
  return next;
}
export async function demoApi(path, opts = {}) {
  const url = new URL(path, location.href), method=(opts.method || 'GET').toUpperCase();
  if (url.origin !== location.origin) throw new Error('Онлайн-демо не использует внешние API');
  if (url.pathname === '/api/projects' && method === 'GET') {
    const data = await Promise.all(names.map(current));
    return data.map(d => ({id:d.id,name:d.name,sourceFile:d.sourceFile,parts:d.parts.length,steps:d.steps.length,
      noHint:d.steps.filter(s=>!d.hints.ru?.[s.hintKey]?.trim()).length,
      review:d.steps.filter(s=>(s.review && !s.reviewResolution)||s.hintStale).length,
      updatedAt:d.updatedAt || d.createdAt,thumb:false,draftVersion:d.draftVersion}));
  }
  const m = /^\/api\/projects\/([a-z]+)(?:\/(.*))?$/.exec(url.pathname);
  if (!m) throw new Error('Эта операция доступна только в полной локальной версии');
  const [,id,route] = m;
  if (method === 'GET' && !route) return current(id);
  if (method === 'PUT' && route === 'thumb.png') return {};
  if (method === 'PUT' && route === 'steps') {
    const old = await current(id), body=JSON.parse(opts.body);
    const next = write(id,{...old,steps:body.steps,hints:body.hints,stats:{...old.stats,steps:body.steps.length}},body.expected_version);
    return confirmed(next);
  }
  if (method === 'PATCH' && !route) {
    const old=await current(id),body=JSON.parse(opts.body);
    return write(id,{...old,name:body.name},body.expected_version);
  }
  throw new Error('В браузерном демо недоступно: нужна локальная версия');
}
