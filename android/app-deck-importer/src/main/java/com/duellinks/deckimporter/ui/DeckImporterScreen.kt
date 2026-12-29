package com.duellinks.deckimporter.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.duellinks.core.updater.UpdateManifest
import com.duellinks.deckimporter.BuildConfig
import com.duellinks.deckimporter.data.ImportConfig
import com.duellinks.deckimporter.data.OverwritePolicy
import com.duellinks.deckimporter.engine.CharacterCatalog

data class PermissionUiState(
    val accessibilityReady: Boolean,
    val overlayReady: Boolean,
    val captureReady: Boolean,
)

data class UpdaterUiState(
    val statusText: String = "当前版本 v${BuildConfig.VERSION_NAME}",
    val busy: Boolean = false,
    val downloadProgress: Float? = null,
    val availableManifest: UpdateManifest? = null,
)

@Composable
fun DeckImporterScreen(
    config: ImportConfig,
    ydkFileName: String?,
    perms: PermissionUiState,
    updaterState: UpdaterUiState,
    logs: List<String>,
    onConfigChange: (ImportConfig) -> Unit,
    onPickYdkFile: () -> Unit,
    onClearYdkFile: () -> Unit,
    onOpenAccessibility: () -> Unit,
    onOpenOverlayPerm: () -> Unit,
    onRequestCapture: () -> Unit,
    onLaunchFloatingAndGame: () -> Unit,
    onCheckAppUpdate: () -> Unit,
    onConfirmAppUpdate: (UpdateManifest) -> Unit,
    onDismissUpdateDialog: () -> Unit,
    onHotUpdateAssets: () -> Unit,
    onShareLogs: () -> Unit,
    onSaveLogsToFile: () -> Unit,
    onCopyLogs: () -> Unit,
    onClearLogs: () -> Unit,
) {
    val scroll = rememberScrollState()

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(DeckColors.BgRoot)
            .verticalScroll(scroll)
            .padding(horizontal = 14.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Header
        Column {
            Text(
                text = "Duel Links 卡组导入器",
                color = DeckColors.TextPrimary,
                fontSize = 20.sp,
                fontWeight = FontWeight.Bold,
            )
            Text(
                text = "v${BuildConfig.VERSION_NAME} · DLM 网址 / YDKE / .ydk / 官方链接 · 缺卡自动预设",
                color = DeckColors.TextSecondary,
                fontSize = 12.sp,
            )
        }

        // 1. Permissions Card
        SectionCard(title = "1. 运行权限准备（免 Root）") {
            PermRow("无障碍手势服务", perms.accessibilityReady, "去开启", onOpenAccessibility)
            PermRow("悬浮窗显示权限", perms.overlayReady, "去授权", onOpenOverlayPerm)
            PermRow("屏幕识别权限（录屏）", perms.captureReady, "立即授权", onRequestCapture)
        }

        // 2. Deck Source Card
        SectionCard(title = "2. 卡组来源") {
            OutlinedTextField(
                value = config.source,
                onValueChange = { onConfigChange(config.copy(source = it)) },
                label = { Text("粘贴 DLM 卡组网址 / ydke:// / Konami 官方链接", fontSize = 12.sp) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onPickYdkFile) {
                    Text("选择本地 .ydk 文件", fontSize = 12.sp)
                }
                if (ydkFileName != null) {
                    Text(
                        text = "已选: $ydkFileName",
                        color = DeckColors.Teal,
                        fontSize = 12.sp,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = onClearYdkFile) {
                        Text("清除", color = DeckColors.Red, fontSize = 12.sp)
                    }
                }
            }
        }

        // 3. Target Character & Slot Card
        SectionCard(title = "3. 目标人物与卡组槽位") {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Checkbox(
                    checked = config.useCurrentEditor,
                    onCheckedChange = { onConfigChange(config.copy(useCurrentEditor = it)) },
                )
                Text(
                    "直接导入当前已打开的单卡组编辑页（不自动切人物）",
                    color = DeckColors.TextPrimary,
                    fontSize = 13.sp,
                )
            }

            if (!config.useCurrentEditor) {
                Spacer(Modifier.height(6.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    DropdownSelector(
                        label = "世界",
                        selected = config.world,
                        options = listOf("自动") + CharacterCatalog.WORLD_ORDER + listOf("当前人物"),
                        onSelect = { onConfigChange(config.copy(world = it)) },
                        modifier = Modifier.weight(0.42f),
                    )
                    CharacterSelectorInput(
                        value = config.character,
                        onValueChange = { onConfigChange(config.copy(character = it)) },
                        modifier = Modifier.weight(0.58f),
                    )
                }

                Spacer(Modifier.height(8.dp))
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text("目标卡组位置：", color = DeckColors.TextSecondary, fontSize = 13.sp)
                    OutlinedButton(
                        onClick = { onConfigChange(config.copy(slotIndex = (config.slotIndex - 1).coerceAtLeast(1))) },
                    ) { Text("-") }
                    Text(
                        text = "第 ${config.slotIndex} 个卡组",
                        color = DeckColors.Accent,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    OutlinedButton(
                        onClick = { onConfigChange(config.copy(slotIndex = (config.slotIndex + 1).coerceAtMost(12))) },
                    ) { Text("+") }
                }
            }
        }

        // 4. Options & Overwrite Policy Card
        SectionCard(title = "4. 导入选项与槽位占用策略") {
            DropdownSelector(
                label = "槽位已有卡组时",
                selected = config.overwritePolicy.label,
                options = OverwritePolicy.entries.map { it.label },
                onSelect = { chosen ->
                    val pol = OverwritePolicy.entries.firstOrNull { it.label == chosen } ?: OverwritePolicy.ASK
                    onConfigChange(config.copy(overwritePolicy = pol))
                },
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                OutlinedTextField(
                    value = config.deckName,
                    onValueChange = { onConfigChange(config.copy(deckName = it)) },
                    label = { Text("卡组名(留空自动)", fontSize = 11.sp) },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
                OutlinedTextField(
                    value = config.skill,
                    onValueChange = { onConfigChange(config.copy(skill = it)) },
                    label = { Text("技能(留空自动)", fontSize = 11.sp) },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(
                    checked = config.importSkill,
                    onCheckedChange = { onConfigChange(config.copy(importSkill = it)) },
                )
                Text("自动导入技能", color = DeckColors.TextPrimary, fontSize = 13.sp)
                Spacer(Modifier.width(12.dp))
                Checkbox(
                    checked = config.autoSave,
                    onCheckedChange = { onConfigChange(config.copy(autoSave = it)) },
                )
                Text("导入后自动保存", color = DeckColors.TextPrimary, fontSize = 13.sp)
            }
        }

        // Primary Launch Button
        Button(
            onClick = onLaunchFloatingAndGame,
            colors = ButtonDefaults.buttonColors(containerColor = DeckColors.PrimaryBtn),
            shape = RoundedCornerShape(10.dp),
            modifier = Modifier
                .fillMaxWidth()
                .height(48.dp),
        ) {
            Text("启动悬浮窗并打开《决斗链接》", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold)
        }

        // 5. In-App Auto-Updater & Hot Card DB Refresh Card
        SectionCard(title = "5. 软件内部更新与卡库热更新") {
            Text(updaterState.statusText, color = DeckColors.TextSecondary, fontSize = 12.sp)
            if (updaterState.downloadProgress != null) {
                Spacer(Modifier.height(6.dp))
                LinearProgressIndicator(
                    progress = { updaterState.downloadProgress.coerceIn(0f, 1f) },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = config.updateMirror,
                onValueChange = { onConfigChange(config.copy(updateMirror = it)) },
                label = { Text("GitHub 加速镜像前缀（可选，如 https://ghfast.top/）", fontSize = 11.sp) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                OutlinedButton(
                    onClick = onCheckAppUpdate,
                    enabled = !updaterState.busy,
                    modifier = Modifier.weight(1f),
                ) { Text("检查软件更新", fontSize = 12.sp) }
                OutlinedButton(
                    onClick = onHotUpdateAssets,
                    enabled = !updaterState.busy,
                    modifier = Modifier.weight(1f),
                ) { Text("更新卡库/技能表", fontSize = 12.sp) }
            }
        }

        // 6. Live Logs & Debug Export
        SectionCard(title = "6. 实时运行日志与调试导出") {
            Row(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                OutlinedButton(
                    onClick = onShareLogs,
                    modifier = Modifier.weight(1f),
                ) { Text("分享日志", fontSize = 11.sp, maxLines = 1) }
                OutlinedButton(
                    onClick = onSaveLogsToFile,
                    modifier = Modifier.weight(1f),
                ) { Text("保存文件", fontSize = 11.sp, maxLines = 1) }
                OutlinedButton(
                    onClick = onCopyLogs,
                    modifier = Modifier.weight(1f),
                ) { Text("复制全部", fontSize = 11.sp, maxLines = 1) }
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "导出将自动附带设备状态、配置、历史崩溃日志与进程 logcat",
                    color = DeckColors.TextSecondary,
                    fontSize = 10.sp,
                    modifier = Modifier.weight(1f),
                )
                TextButton(onClick = onClearLogs) {
                    Text("清空", color = DeckColors.TextSecondary, fontSize = 11.sp)
                }
            }
            val recent = logs.takeLast(40)
            Text(
                text = if (recent.isEmpty()) "暂无日志，点击上方按钮启动悬浮窗后开始导入。" else recent.joinToString("\n"),
                color = DeckColors.TextSecondary,
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                lineHeight = 15.sp,
            )
        }
    }

    updaterState.availableManifest?.let { manifest ->
        AlertDialog(
            onDismissRequest = onDismissUpdateDialog,
            title = { Text("发现新版本 v${manifest.versionName}") },
            text = { Text(manifest.changelog.ifBlank { "包含最新优化与修复，点击立即下载安装。" }) },
            confirmButton = {
                Button(onClick = { onConfirmAppUpdate(manifest) }) {
                    Text("立即下载并安装")
                }
            },
            dismissButton = {
                TextButton(onClick = onDismissUpdateDialog) {
                    Text("稍后再说")
                }
            },
        )
    }
}

@Composable
private fun SectionCard(title: String, content: @Composable () -> Unit) {
    Card(
        colors = CardDefaults.cardColors(containerColor = DeckColors.BgCard),
        border = BorderStroke(1.dp, DeckColors.Border),
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Text(
                text = title,
                color = DeckColors.Accent,
                fontSize = 13.sp,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.height(8.dp))
            content()
        }
    }
}

@Composable
private fun PermRow(label: String, ready: Boolean, btnLabel: String, onClick: () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = if (ready) "● $label（已就绪）" else "● $label（未开启）",
            color = if (ready) DeckColors.Green else DeckColors.Amber,
            fontSize = 13.sp,
            modifier = Modifier.weight(1f),
        )
        if (!ready) {
            OutlinedButton(onClick = onClick) {
                Text(btnLabel, fontSize = 12.sp)
            }
        }
    }
}

@Composable
private fun DropdownSelector(
    label: String,
    selected: String,
    options: List<String>,
    onSelect: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    var expanded by remember { mutableStateOf(false) }
    Box(modifier = modifier) {
        OutlinedButton(
            onClick = { expanded = true },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("$label: $selected", fontSize = 12.sp, maxLines = 1)
        }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            options.forEach { opt ->
                DropdownMenuItem(
                    text = { Text(opt, fontSize = 13.sp) },
                    onClick = {
                        expanded = false
                        onSelect(opt)
                    },
                )
            }
        }
    }
}

@Composable
private fun CharacterSelectorInput(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    var expanded by remember { mutableStateOf(false) }
    Box(modifier = modifier) {
        OutlinedTextField(
            value = value,
            onValueChange = onValueChange,
            label = { Text("人物名(留空=当前)", fontSize = 11.sp) },
            trailingIcon = {
                TextButton(onClick = { expanded = true }) {
                    Text("选", fontSize = 12.sp)
                }
            },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            CharacterCatalog.COMMON_CHARACTER_NAMES.forEach { name ->
                DropdownMenuItem(
                    text = { Text(name, fontSize = 13.sp) },
                    onClick = {
                        expanded = false
                        onValueChange(name)
                    },
                )
            }
        }
    }
}
