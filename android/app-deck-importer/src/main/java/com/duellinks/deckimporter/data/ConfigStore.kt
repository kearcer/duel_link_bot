package com.duellinks.deckimporter.data

import android.content.Context

class ConfigStore(context: Context) {
    private val prefs = context.getSharedPreferences("deck_importer_config", Context.MODE_PRIVATE)

    fun load(): ImportConfig = ImportConfig(
        source = prefs.getString("source", "") ?: "",
        world = prefs.getString("world", "自动") ?: "自动",
        character = prefs.getString("character", "") ?: "",
        slotIndex = prefs.getInt("slot_index", 2).coerceIn(1, 12),
        useCurrentEditor = prefs.getBoolean("use_current_editor", false),
        deckName = prefs.getString("deck_name", "") ?: "",
        skill = prefs.getString("skill", "") ?: "",
        importSkill = prefs.getBoolean("import_skill", true),
        autoSave = prefs.getBoolean("auto_save", true),
        overwritePolicy = OverwritePolicy.fromCode(prefs.getString("overwrite_policy", OverwritePolicy.ASK.code)),
        updateMirror = prefs.getString("update_mirror", "") ?: "",
    )

    fun save(cfg: ImportConfig) {
        prefs.edit()
            .putString("source", cfg.source)
            .putString("world", cfg.world)
            .putString("character", cfg.character)
            .putInt("slot_index", cfg.slotIndex.coerceIn(1, 12))
            .putBoolean("use_current_editor", cfg.useCurrentEditor)
            .putString("deck_name", cfg.deckName)
            .putString("skill", cfg.skill)
            .putBoolean("import_skill", cfg.importSkill)
            .putBoolean("auto_save", cfg.autoSave)
            .putString("overwrite_policy", cfg.overwritePolicy.code)
            .putString("update_mirror", cfg.updateMirror)
            .apply()
    }

    fun updateOverwritePolicy(policy: OverwritePolicy) {
        prefs.edit().putString("overwrite_policy", policy.code).apply()
    }
}
