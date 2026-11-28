/* AGY-Tavern Management Actions: Delete controls (Codex / World Tree / Cards / Scenarios / Lorebooks) & Custom Writing Presets */

async function deleteEntityItem(entityId, name) {
  if (!confirm(`确定从当前剧场的角色图鉴中移除「${name || entityId}」吗？`)) return;
  await api("/api/session/entity/delete", { entity_id: entityId });
  toast(`已从图鉴移除：${name || entityId}`);
  await refresh(true);
}

async function deleteTreeNodeItem(nodeId, floor) {
  if (!confirm(`确定删除世界树节点 F${floor} (${nodeId}) 及其全部后续子节点吗？\n受影响的分支将自动回退到父节点。`)) return;
  const res = await api("/api/session/tree/delete", { node_id: nodeId });
  SELECTED_TREE_NODE = res.head_id || null;
  toast(`已删除 ${res.deleted_count} 个世界树节点，当前分支停留在 F${res.floor}`);
  await refresh(true);
}

async function deleteCharacterItem(charId, name) {
  if (!confirm(`确定永久删除角色卡「${name || charId}」吗？（已有存档不会被删除）`)) return;
  await api("/api/character/delete", { id: charId });
  toast(`已删除角色卡：${name || charId}`);
  await refresh(true);
}

async function deleteScenarioItem(scenId, name) {
  if (!confirm(`确定永久删除剧本「${name || scenId}」吗？（已开局的剧场存档不受影响）`)) return;
  await api("/api/scenario/delete", { id: scenId });
  toast(`已删除剧本：${name || scenId}`);
  await refresh(true);
}

async function deleteLorebookItem(bookId, name) {
  if (!confirm(`确定永久删除整本世界书「${name || bookId}」吗？`)) return;
  await api("/api/lorebook/delete", { book_id: bookId });
  toast(`已删除世界书：${name || bookId}`);
  await refresh(true);
}

async function deleteLoreEntryItem(bookId, uid, comment) {
  if (!confirm(`确定删除世界书词条「${comment || uid}」吗？`)) return;
  await api("/api/lorebook/delete_entry", { book_id: bookId, uid });
  toast(`已删除词条：${comment || uid}`);
  await refresh(true);
}

/* ---- Custom Writing Style Presets ---- */
function openPresetModal(presetId) {
  const existing = presetId ? (DATA.presets || []).find(p => p.id === presetId) : null;
  document.getElementById("prTitle").textContent = existing ? `✍️ 编辑文风预设：${existing.name}` : "✍️ 新建自定义文风预设";
  document.getElementById("prId").value = existing ? existing.id : "";
  document.getElementById("prName").value = existing ? existing.name : "";
  document.getElementById("prSys").value = existing ? (existing.system_instructions || "") : "";
  document.getElementById("prStyle").value = existing ? (existing.style_guidelines || "") : "";
  openModal("presetModal");
}

async function submitPresetModal() {
  const id = document.getElementById("prId").value.trim() || undefined;
  const name = document.getElementById("prName").value.trim();
  const system_instructions = document.getElementById("prSys").value.trim();
  const style_guidelines = document.getElementById("prStyle").value.trim();
  if (!name) return toast("请输入文风预设名称");
  if (!system_instructions && !style_guidelines) return toast("请至少填写一项系统指令或文风细则");
  await api("/api/preset/save", { id, name, system_instructions, style_guidelines });
  closeModal("presetModal");
  toast(`已保存自定义文风：${name}`);
  await refresh(true);
}

async function deletePresetItem(presetId, name) {
  if (!confirm(`确定删除文风预设「${name || presetId}」吗？`)) return;
  await api("/api/preset/delete", { id: presetId });
  toast(`已删除文风预设：${name || presetId}`);
  await refresh(true);
}
