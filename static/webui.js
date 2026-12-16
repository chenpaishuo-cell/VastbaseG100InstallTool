const osLogoMap = {
  ubuntu: "img/ubuntu.svg",
  centos: "img/centos.svg",
  rhel: "img/rhel.svg",
  "red hat": "img/rhel.svg",
  debian: "img/debian.svg",
  kylin: "img/kylin.png",
  uos: "img/uos.svg",
  openeuler: "img/openeuler.svg",
  rocky: "img/rocky.svg",
  anolis: "img/anolis.svg",
};

function osLogo(osName) {
  const lower = (osName || "").toLowerCase();
  for (const [key, logo] of Object.entries(osLogoMap)) {
    if (lower.includes(key)) return logo;
  }
  return "img/linux.svg";
}

const topology = {
  "1dn": { cm: 0, dn: 1 },
  "1cm1dn": { cm: 1, dn: 1 },
  "2cm2dn": { cm: 2, dn: 2 },
  "3cm2dn": { cm: 3, dn: 2 },
  "3cm3dn": { cm: 3, dn: 3 },
};

const machineGrid = document.querySelector("#machineGrid");
const template = document.querySelector("#machineTemplate");
const asyncPassword = document.querySelector("#asyncPassword");
const dataDir = document.querySelector("#dataDir");
const softSite = document.querySelector("#softSite");
const username = document.querySelector("#username");
const homeSite = document.querySelector("#homeSite");
const hasSite = document.querySelector("#hasSite");
const toolSite = document.querySelector("#toolSite");
const backupLogDir = document.querySelector("#backupLogDir");
const clockRow = document.querySelector("#clockRow");
const vipInput = document.querySelector("#vipInput");
const cmPort = document.querySelector("#cmPort");
const flowPostinstall = document.querySelector("#flowPostinstall");
const flowPrepare = document.querySelector("input[name='flowPrepare']");
const flowPreinstall = document.querySelector("input[name='flowPreinstall']");
const postFlow = document.querySelector("#postFlow");
const osPatchFlow = document.querySelector("#osPatchFlow");
const strictDepsFlow = document.querySelector("#strictDepsFlow");
const systemdOption = document.querySelector("#systemdOption");
const configBtn = document.querySelector("#configBtn");
const submitBtn = document.querySelector("#submitBtn");
const form = document.querySelector("#installForm");
const DRAFT_KEY = "autoInstallPython.webuiDraft.v1";
const fileFieldNames = ["dbPackage", "hasPackage", "licenseFile", "yumRepo", "oswatchPackage"];

function requireElement(element, selector) {
  if (!element) {
    throw new Error(`页面缺少必要节点: ${selector}`);
  }
  return element;
}

[
  ["#machineGrid", machineGrid],
  ["#machineTemplate", template],
  ["#asyncPassword", asyncPassword],
  ["#dataDir", dataDir],
  ["#softSite", softSite],
  ["#username", username],
  ["#homeSite", homeSite],
  ["#hasSite", hasSite],
  ["#toolSite", toolSite],
  ["#backupLogDir", backupLogDir],
  ["#clockRow", clockRow],
  ["#vipInput", vipInput],
  ["#cmPort", cmPort],
  ["#flowPostinstall", flowPostinstall],
  ["#postFlow", postFlow],
  ["#osPatchFlow", osPatchFlow],
  ["#strictDepsFlow", strictDepsFlow],
  ["#systemdOption", systemdOption],
  ["#configBtn", configBtn],
  ["#submitBtn", submitBtn],
  ["#installForm", form],
].forEach(([selector, element]) => requireElement(element, selector));

let softSiteTouched = false;
let userDirTouched = {
  home: false,
  has: false,
  tool: false,
  backupLog: false,
};
let restoredMachines = null;
let saveDraftTimer = null;

function selectedMode() {
  return document.querySelector("input[name='mode']:checked").value;
}

function nodeCount(mode) {
  const item = topology[mode];
  return Math.max(item.cm, item.dn, 1);
}

function syncPasswordFromFirst() {
  if (asyncPassword.checked) return;
  const passwords = [...document.querySelectorAll(".machine-password")];
  const first = passwords[0]?.value || "";
  passwords.slice(1).forEach(input => {
    input.value = first;
    input.disabled = true;
  });
}

function renderMachines() {
  const mode = selectedMode();
  const count = nodeCount(mode);
  const previous = restoredMachines || collectMachines();
  restoredMachines = null;
  machineGrid.innerHTML = "";

  for (let index = 0; index < count; index += 1) {
    const node = template.content.cloneNode(true);
    const card = node.querySelector(".machine-card");
    const old = previous[index] || {};
    card.dataset.index = index;
    card.dataset.cpuCores = old.cpuCores || "";
    card.dataset.memoryGb = old.memoryGb || "";
    card.dataset.diskInfo = old.diskInfo ? JSON.stringify(old.diskInfo) : "";
    node.querySelector("h4").textContent = machineTitle(index, old);
    node.querySelector(".machine-ip").value = old.ip || "";
    node.querySelector(".machine-port").value = old.port || "22";
    node.querySelector(".machine-user").value = old.user || "root";
    node.querySelector(".machine-password").value = old.rootPassword || previous[0]?.rootPassword || "";
    node.querySelector(".machine-service-ip").value = old.serviceIp || "";
    node.querySelector(".machine-internal-ip").value = old.internalIp || "";
    const intSshPortEl = node.querySelector(".machine-internal-ssh-port");
    if (intSshPortEl) intSshPortEl.value = old.internalSshPort || "";
    node.querySelector(".machine-hostname").value = old.hostname || "";
    node.querySelector(".os-line").textContent = old.os ? `${old.os} / ${old.version || "已连接"}` : "Linux / 待连接";
    node.querySelector(".os-logo").src = `/static/${osLogo(old.os)}`;
    card.dataset.os = old.os || "";
    card.dataset.version = old.version || "";
    card.dataset.packageManager = old.packageManager || "";
    card.dataset.pkgEcosystem = old.pkgEcosystem || "";

    const multi = node.querySelector(".machine-multi");
    const nicFields = node.querySelector(".nic-fields");
    multi.checked = Boolean(old.multiNic);
    nicFields.classList.toggle("hidden", !multi.checked);
    multi.addEventListener("change", () => {
      const checked = multi.checked;
      document.querySelectorAll(".machine-multi").forEach(cb => {
        cb.checked = checked;
      });
      document.querySelectorAll(".nic-fields").forEach(f => {
        f.classList.toggle("hidden", !checked);
      });
      scheduleSaveDraft();
    });

    const changeHostname = node.querySelector(".machine-change-hostname");
    const hostname = node.querySelector(".machine-hostname");
    changeHostname.checked = Boolean(old.changeHostname);
    hostname.disabled = !changeHostname.checked;
    changeHostname.addEventListener("change", () => {
      hostname.disabled = !changeHostname.checked;
      if (changeHostname.checked) hostname.focus();
      scheduleSaveDraft();
    });

    node.querySelector(".machine-password").addEventListener("input", syncPasswordFromFirst);
    card.addEventListener("input", scheduleSaveDraft);
    node.querySelector(".connect-btn").addEventListener("click", () => connectMachine(card));
    machineGrid.appendChild(node);
  }

  syncPasswordState();
  updateTopologyControls();
}

function syncPasswordState() {
  const passwords = [...document.querySelectorAll(".machine-password")];
  passwords.forEach((input, index) => {
    input.disabled = !asyncPassword.checked && index > 0;
  });
  syncPasswordFromFirst();
  scheduleSaveDraft();
}

function collectMachines() {
  return [...document.querySelectorAll(".machine-card")].map(card => ({
    ip: card.querySelector(".machine-ip").value.trim(),
    port: card.querySelector(".machine-port").value.trim() || "22",
    user: (card.querySelector(".machine-user") || {}).value?.trim() || "root",
    rootPassword: card.querySelector(".machine-password").value,
    multiNic: card.querySelector(".machine-multi").checked,
    serviceIp: card.querySelector(".machine-service-ip").value.trim(),
    internalIp: card.querySelector(".machine-internal-ip").value.trim(),
    internalSshPort: (card.querySelector(".machine-internal-ssh-port") || {}).value?.trim() || "",
    changeHostname: card.querySelector(".machine-change-hostname").checked,
    hostname: card.querySelector(".machine-hostname").value.trim(),
    os: card.dataset.os || "",
    version: card.dataset.version || "",
    packageManager: card.dataset.packageManager || "",
    pkgEcosystem: card.dataset.pkgEcosystem || "",
    cpuCores: card.dataset.cpuCores || "",
    memoryGb: card.dataset.memoryGb || "",
    diskInfo: parseDatasetJson(card.dataset.diskInfo),
  }));
}

function parseDatasetJson(value) {
  if (!value) return null;
  try {
    return JSON.parse(value);
  } catch {
    return null;
  }
}

function machineTitle(index, data = {}) {
  const cpu = data.cpuCores || "";
  const memory = data.memoryGb || "";
  if (cpu && memory) return `机器 ${index + 1} ${cpu}C / ${memory}GB`;
  return `机器 ${index + 1}`;
}

async function connectMachine(card) {
  const result = card.querySelector(".connect-result");
  result.className = "connect-result";
  result.textContent = "正在连接...";
  const payload = {
    ip: card.querySelector(".machine-ip").value.trim(),
    port: card.querySelector(".machine-port").value.trim() || "22",
    rootPassword: card.querySelector(".machine-password").value,
    sshUser: (card.querySelector(".machine-user") || {}).value?.trim() || "root",
  };

  try {
    const response = await fetch("/api/connect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.message || "连接失败");

    card.dataset.os = data.os;
    card.dataset.version = data.version;
    card.dataset.packageManager = data.packageManager;
    card.dataset.pkgEcosystem = data.pkgEcosystem || "";
    card.dataset.cpuCores = data.cpuCores || "";
    card.dataset.memoryGb = data.memoryGb || "";
    card.dataset.diskInfo = JSON.stringify(data.diskInfo || null);
    card.querySelector("h4").textContent = machineTitle(Number(card.dataset.index), data);
    card.querySelector(".os-line").textContent = `${data.os} / ${data.version}`;
    card.querySelector(".os-logo").src = `/static/${osLogo(data.os)}`;
    const hostname = card.querySelector(".machine-hostname");
    if (!card.querySelector(".machine-change-hostname").checked) hostname.value = data.hostname;
    result.textContent = `连接成功：${data.hostname}`;
    result.classList.add("ok");
    updatePackageFields();
    fetchOsPatches(card);
    checkOsConsistency();
    scheduleSaveDraft();
  } catch (error) {
    result.textContent = error.message;
    result.classList.add("bad");
  }
}

function readDraft() {
  try {
    return JSON.parse(localStorage.getItem(DRAFT_KEY) || "null");
  } catch {
    return null;
  }
}

function writeDraft() {
  const fields = {};
  [...form.elements].forEach(element => {
    if (!element.name || element.type === "file") return;
    if (element.type === "radio") {
      if (element.checked) fields[element.name] = element.value;
      return;
    }
    if (element.type === "checkbox") {
      fields[element.name] = element.checked;
      return;
    }
    fields[element.name] = element.value;
  });

  const fileNames = {};
  fileFieldNames.forEach(name => {
    const input = form.querySelector(`input[type="file"][name="${name}"]`);
    const existing = readDraft()?.fileNames?.[name] || "";
    fileNames[name] = input?.files?.[0]?.name || existing;
  });

  // draft 不缓存密码字段（dbPassword/rootPassword/vbadminPassword/machine rootPassword），
  // 避免多套安装复用旧密码 → GAUSS-50306。密码每次默认或用户重新填。
  const draftFields = {...fields};
  delete draftFields.dbPassword;
  delete draftFields.rootPassword;
  delete draftFields.vbadminPassword;
  const draftMachines = collectMachines().map(m => ({...m, rootPassword: ""}));
  localStorage.setItem(DRAFT_KEY, JSON.stringify({
    fields: draftFields,
    machines: draftMachines,
    asyncPassword: asyncPassword.checked,
    softSiteTouched,
    userDirTouched,
    fileNames,
    savedAt: new Date().toISOString(),
  }));
}

function scheduleSaveDraft() {
  clearTimeout(saveDraftTimer);
  saveDraftTimer = setTimeout(writeDraft, 150);
}

function restoreDraft() {
  const draft = readDraft();
  if (!draft) return;

  Object.entries(draft.fields || {}).forEach(([name, value]) => {
    const elements = [...form.elements].filter(element => element.name === name);
    elements.forEach(element => {
      if (element.type === "radio") {
        element.checked = element.value === value;
      } else if (element.type === "checkbox") {
        element.checked = Boolean(value);
      } else if (element.type !== "file") {
        element.value = value;
      }
    });
  });

  asyncPassword.checked = Boolean(draft.asyncPassword);
  softSiteTouched = Boolean(draft.softSiteTouched);
  userDirTouched = { ...userDirTouched, ...(draft.userDirTouched || {}) };
  restoredMachines = Array.isArray(draft.machines) ? draft.machines : null;
}

function appendSavedFileNames(data) {
  const draft = readDraft();
  const fileNames = draft?.fileNames || {};
  fileFieldNames.forEach(name => {
    const input = form.querySelector(`input[type="file"][name="${name}"]`);
    if ((!input || input.files.length === 0) && fileNames[name]) {
      data.set(`${name}Name`, fileNames[name]);
    }
  });
}

function updateTopologyControls() {
  const mode = selectedMode();
  const item = topology[mode];
  clockRow.classList.toggle("hidden", item.cm <= 1);
  vipInput.disabled = item.dn <= 1;
  cmPort.disabled = item.cm <= 0;
  systemdOption.classList.toggle("hidden", mode !== "1dn");
}

function checkOsConsistency() {
  const cards = [...document.querySelectorAll(".machine-card")];
  const connected = cards.filter(card => card.dataset.os);
  const osWarn = document.querySelector("#osWarn");

  if (connected.length <= 1) {
    osWarn.classList.add("hidden");
    submitBtn.disabled = false;
    return;
  }

  const first = connected[0];
  const ref = { os: first.dataset.os, version: first.dataset.version };
  const mismatch = connected.slice(1).some(card =>
    card.dataset.os !== ref.os || card.dataset.version !== ref.version
  );

  if (mismatch) {
    osWarn.classList.remove("hidden");
    submitBtn.disabled = false;
  } else {
    osWarn.classList.add("hidden");
    submitBtn.disabled = false;
  }
}

function updatePackageFields() {
  const machines = collectMachines();
  const showYum = machines.length === 0 || machines.some(item => item.packageManager === "yum");
  document.querySelectorAll(".yum-field").forEach(field => field.classList.toggle("hidden", !showYum));
}

function refreshUserDirs() {
  const value = username.value.trim() || "vastbase";
  if (!userDirTouched.home) homeSite.value = `/home/${value}/vasthome`;
  if (!userDirTouched.has) hasSite.value = `/home/${value}/has`;
  if (!userDirTouched.tool) toolSite.value = `/home/${value}/tool`;
  if (!userDirTouched.backupLog) backupLogDir.value = `/home/${value}/vbbackup`;
}

document.querySelectorAll("input[name='mode']").forEach(input => {
  input.addEventListener("change", () => {
    renderMachines();
    scheduleSaveDraft();
  });
});

asyncPassword.addEventListener("change", syncPasswordState);
dataDir.addEventListener("input", () => {
  if (!softSiteTouched) softSite.value = `${dataDir.value.replace(/\/$/, "")}/soft`;
});
softSite.addEventListener("input", () => softSiteTouched = true);
username.addEventListener("input", refreshUserDirs);
homeSite.addEventListener("input", () => userDirTouched.home = true);
hasSite.addEventListener("input", () => userDirTouched.has = true);
toolSite.addEventListener("input", () => userDirTouched.tool = true);
backupLogDir.addEventListener("input", () => userDirTouched.backupLog = true);

flowPostinstall.addEventListener("change", () => {
  postFlow.classList.toggle("hidden", !flowPostinstall.checked);
});

// 安装包已在目标机器上：勾选后展开远端路径输入（scp 慢场景免上传）
const packagesOnTarget = document.querySelector("#packagesOnTarget");
const remotePackageFields = document.querySelector("#remotePackageFields");
if (packagesOnTarget && remotePackageFields) {
  packagesOnTarget.addEventListener("change", () => {
    remotePackageFields.classList.toggle("hidden", !packagesOnTarget.checked);
    scheduleSaveDraft();
  });
}

flowPrepare.addEventListener("change", () => {
  if (!flowPrepare.checked) {
    osPatchFlow.classList.add("hidden");
    strictDepsFlow.classList.add("hidden");
  } else {
    if (osPatchFlow.children.length) osPatchFlow.classList.remove("hidden");
    strictDepsFlow.classList.remove("hidden");
  }
});

// OS Patch 动态渲染
const _osPatchCache = {};

async function fetchOsPatches(card) {
  const os = (card.dataset.os || "").toLowerCase();
  if (!os) return;
  if (_osPatchCache[os]) return;
  try {
    const resp = await fetch("/api/os-patches", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ os }),
    });
    const data = await resp.json();
    if (data.ok && data.patches.length) {
      _osPatchCache[os] = data.patches;
      refreshOsPatchUI();
    }
  } catch (_) {}
}

function refreshOsPatchUI() {
  const patchMap = new Map();
  for (const patches of Object.values(_osPatchCache)) {
    for (const p of patches) {
      if (!patchMap.has(p.id)) patchMap.set(p.id, p);
    }
  }
  osPatchFlow.innerHTML = "";
  if (!patchMap.size) {
    osPatchFlow.classList.add("hidden");
    return;
  }
  for (const [id, p] of patchMap) {
    const label = document.createElement("label");
    label.title = p.description;
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.name = "osPatches";
    cb.value = id;
    cb.checked = true;
    label.append(cb, document.createTextNode("OS Patch: " + p.name));
    osPatchFlow.appendChild(label);
  }
  if (flowPrepare.checked) osPatchFlow.classList.remove("hidden");
}

form.addEventListener("input", scheduleSaveDraft);
form.addEventListener("change", scheduleSaveDraft);

function buildFormData() {
  writeDraft();
  const machines = collectMachines();
  const data = new FormData(form);
  data.set("machines", JSON.stringify(machines));
  appendSavedFileNames(data);
  return { data, machines };
}

function validateMachineIps(machines) {
  const firstEmpty = machines.findIndex(item => !item.ip);
  if (firstEmpty >= 0) {
    alert(`请填写机器 ${firstEmpty + 1} 的 IP 地址`);
    return false;
  }
  return true;
}

configBtn.addEventListener("click", async () => {
  const { data } = buildFormData();
  configBtn.disabled = true;
  configBtn.textContent = "正在生成...";

  try {
    const response = await fetch("/api/config/download", { method: "POST", body: data });
    if (!response.ok) throw new Error("生成配置失败");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "install_config.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) {
    alert(error.message);
  } finally {
    configBtn.disabled = false;
    configBtn.textContent = "生成配置";
  }
});

// v2.0.13：WDR 快照与 vb_tool AWR 互斥（二选一，勾选其一自动取消另一项）
const wdrSnapshotBox = document.querySelector('input[name="wdrSnapshot"]');
const vbToolAwrBox = document.querySelector('input[name="vbToolAwr"]');
if (wdrSnapshotBox && vbToolAwrBox) {
  wdrSnapshotBox.addEventListener("change", () => {
    if (wdrSnapshotBox.checked && vbToolAwrBox.checked) vbToolAwrBox.checked = false;
  });
  vbToolAwrBox.addEventListener("change", () => {
    if (vbToolAwrBox.checked && wdrSnapshotBox.checked) wdrSnapshotBox.checked = false;
  });
}

submitBtn.addEventListener("click", async () => {
  const { data, machines } = buildFormData();
  if (!validateMachineIps(machines)) return;

  // v2.0.11：勾了「清理旧安装」时二次确认（默认不勾；清理会 pkill/删目录，
  // 复用仲裁/同机多实例场景可能误杀旧集群）
  const cleanupChecked = document.querySelector('input[name="flowCleanup"]');
  if (cleanupChecked && cleanupChecked.checked) {
    if (!confirm("已勾选「清理旧安装」：将停止并清除目标机上的既有 VastBase 安装产物（进程/目录/环境变量）。\n\n如果目标机上运行着其它集群或实例（如复用仲裁节点），清理可能将其误杀（脑裂风险）。\n确认继续吗？")) {
      return;
    }
  }

  submitBtn.disabled = true;
  submitBtn.textContent = "正在创建任务...";

  try {
    const response = await fetch("/api/install", { method: "POST", body: data });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.message || "创建任务失败");
    // 2.0：新标签页看进度，配置页保留，可继续配下一台
    window.open(payload.logUrl, "_blank");
    if (typeof refreshTasks === "function") refreshTasks();
    // v3.0.1（T4）：上传件覆盖回显（sha256 指纹随任务留痕）
    const gucNote = payload.gucUploadInfo
      ? `\n${payload.gucUploadInfo}` : "";
    alert("安装任务已提交，进度已在新标签页打开。可继续配置下一台。" + gucNote);
    submitBtn.disabled = false;
    submitBtn.textContent = "执行安装";
  } catch (error) {
    alert(error.message);
    submitBtn.disabled = false;
    submitBtn.textContent = "执行安装";
  }
});

restoreDraft();
renderMachines();
updateTopologyControls();
postFlow.classList.toggle("hidden", !flowPostinstall.checked);
strictDepsFlow.classList.toggle("hidden", !flowPrepare.checked);
updatePackageFields();
checkOsConsistency();

// GUC 脚本列表加载
const gucConf = document.querySelector("#gucConf");
if (gucConf) {
  const draft = readDraft();
  const saved = draft?.fields?.gucConf || "";
  fetch("/api/guc-scripts")
    .then(resp => resp.json())
    .then(data => {
      if (!data.ok || !data.scripts.length) return;
      gucConf.innerHTML = "";
      // 自动匹配：按上传安装包版本+架构选脚本（2.2.19 按 PSU 段映射 308/309 系）
      const autoOpt = document.createElement("option");
      autoOpt.value = "auto";
      autoOpt.textContent = "自动匹配（按安装包版本）";
      gucConf.appendChild(autoOpt);
      // v3.0.1（T5）：内置脚本选项带更新时间标注（meta 键 = 文件名去壳）
      const meta = data.meta || {};
      const metaFor = (path) => {
        const m = path.match(/^config\/vb_guc_conf(?:_(.+))?\.sh$/);
        if (!m) return null;
        return meta[m[1] || "generic"] || null;
      };
      let staleSeen = false;
      data.scripts.forEach(path => {
        const opt = document.createElement("option");
        opt.value = path;
        let label = path.replace(/^config\//, "");
        const entry = metaFor(path);
        if (entry && entry.synced_at) {
          label += `（更新 ${entry.synced_at}${entry.stale ? " ⚠已改动未登记" : ""}）`;
          if (entry.stale) staleSeen = true;
        }
        opt.textContent = label;
        gucConf.appendChild(opt);
      });
      const metaHint = document.getElementById("gucBuiltinMeta");
      if (metaHint) {
        const groups = {};
        Object.entries(meta).forEach(([k, v]) => {
          const g = v.synced_at + (v.stale ? "⚠" : "");
          (groups[g] = groups[g] || new Set()).add(k.split("_")[0]);
        });
        const parts = Object.entries(groups).map(([date, fams]) =>
          `${[...fams].sort().join("/")} 系 ${date}`);
        metaHint.textContent = `内置脚本更新时间：${parts.join("；")}。` +
          "2.2.19 按 PSU 段自动归入 308/309 系（PSU0~4→308，PSU5+→309）。" +
          (staleSeen ? " ⚠ 有脚本改动后未同步登记（guc_builtin_meta.json）。" : "") +
          "标准团队有新版请用下方上传控件覆盖。";
      }
      const want = saved || "auto";
      if ([...gucConf.options].some(o => o.value === want)) {
        gucConf.value = want;
      }
    });
}
// 按钮跟随下拉选择
const gucConfSel = document.getElementById('gucConf');
const gucEditorBtn = document.getElementById('gucEditorBtn');
if (gucConfSel && gucEditorBtn) {
  const sync = () => { gucEditorBtn.href = '/guc-editor?script=' + encodeURIComponent(gucConfSel.value); };
  gucConfSel.addEventListener('change', sync); sync();
}

// ===== 2.0 任务列表区 =====
const tasksListEl = document.querySelector("#tasksList");
const maxConcurrencyLabel = document.querySelector("#maxConcurrencyLabel");
let tasksTimer = null;

function statusBadge(status) {
  const map = {
    queued: '<span class="px-2 py-0.5 rounded bg-gray-200 text-gray-700">排队中</span>',
    running: '<span class="px-2 py-0.5 rounded bg-blue-100 text-blue-700">进行中</span>',
    success: '<span class="px-2 py-0.5 rounded bg-green-100 text-green-700">✓ 成功</span>',
    failed: '<span class="px-2 py-0.5 rounded bg-red-100 text-red-700">✗ 失败</span>',
  };
  return map[status] || status;
}

function elapsedText(createdAt) {
  if (!createdAt) return "";
  const sec = Math.floor(Date.now() / 1000 - createdAt);
  if (sec < 60) return sec + "秒";
  if (sec < 3600) return Math.floor(sec / 60) + "分";
  return Math.floor(sec / 3600) + "时";
}

function renderTasks(payload) {
  if (maxConcurrencyLabel) {
    maxConcurrencyLabel.textContent = "最大并发 " + payload.maxConcurrency;
  }
  const jobs = payload.jobs || [];
  if (!jobs.length) {
    tasksListEl.innerHTML = '<p class="text-gray-400">暂无任务</p>';
    return;
  }
  tasksListEl.innerHTML = jobs.map(function (j) {
    // 操作按钮：running→停止；完成(success/failed)→删除；都可查看进度
    var actions = '<a href="/logs/' + j.jobId + '" target="_blank" class="text-blue-600 underline ml-2">查看进度</a>';
    if (j.status === "running") {
      actions += ' <button onclick="stopTask(\'' + j.jobId + '\')" class="text-red-600 underline ml-2">停止</button>';
    } else if (j.status === "success" || j.status === "failed") {
      actions += ' <button onclick="deleteTask(\'' + j.jobId + '\')" class="text-gray-500 underline ml-2">删除</button>';
    }
    return '<div class="flex items-center justify-between border-b pb-1">'
      + '<div>' + statusBadge(j.status) + ' '
      + '<span class="font-mono">' + (j.primaryIp || "?") + '</span> '
      + '<span class="text-gray-500">' + (j.mode || "") + ' · ' + elapsedText(j.createdAt) + '</span>'
      + '</div>'
      + '<div>' + actions + '</div>'
      + '</div>';
  }).join("");
}

async function stopTask(jobId) {
  if (!confirm("确定停止该任务？")) return;
  try {
    const resp = await fetch("/api/jobs/" + jobId + "/stop", { method: "POST" });
    const data = await resp.json();
    if (!resp.ok || !data.ok) alert(data.message || "停止失败");
    refreshTasks();
  } catch (e) { alert("停止请求失败"); }
}

async function deleteTask(jobId) {
  if (!confirm("确定删除该任务记录？")) return;
  try {
    const resp = await fetch("/api/jobs/" + jobId, { method: "DELETE" });
    const data = await resp.json();
    if (!resp.ok || !data.ok) alert(data.message || "删除失败");
    refreshTasks();
  } catch (e) { alert("删除请求失败"); }
}

async function refreshTasks() {
  try {
    const resp = await fetch("/api/jobs");
    if (resp.ok) renderTasks(await resp.json());
  } catch (e) { /* 忽略轮询错误 */ }
}

if (tasksListEl) {
  refreshTasks();
  tasksTimer = setInterval(refreshTasks, 3000);
}


// v2.0.13：版本更新公告窗（/api/whats-new，localStorage 按版本去重）
// 勾选「下次不再显示」并关闭时才写入已读标记；未勾选则每次启动都提示。
(async function showWhatsNew() {
  const modal = document.getElementById("whatsNewModal");
  if (!modal) return;
  try {
    const resp = await fetch("/api/whats-new");
    if (!resp.ok) return;
    const data = await resp.json();
    if (!data.version || !(data.items || []).length) return;
    if (localStorage.getItem("vbWhatsNewSeen") === data.version) return;
    document.getElementById("whatsNewTitle").textContent =
      data.title || ("v" + data.version + " 更新要点");
    document.getElementById("whatsNewDate").textContent = data.date || "";
    const ol = document.getElementById("whatsNewItems");
    data.items.forEach(function (item) {
      const p = document.createElement("p");
      p.textContent = item;
      p.style.margin = "0 0 6px 0";
      ol.appendChild(p);
    });
    modal.style.display = "flex";
    document.getElementById("whatsNewClose").addEventListener("click", function () {
      if (document.getElementById("whatsNewDontShow").checked) {
        localStorage.setItem("vbWhatsNewSeen", data.version);
      }
      modal.style.display = "none";
    });
  } catch (e) { /* 公告拉取失败不阻塞主流程 */ }
})();