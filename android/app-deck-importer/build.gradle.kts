plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
}

val appVersionCode = (project.findProperty("versionCode") as String?)?.toIntOrNull() ?: 1
val appVersionName = (project.findProperty("versionName") as String?) ?: "1.0.0"

android {
    namespace = "com.duellinks.deckimporter"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.duellinks.deckimporter"
        minSdk = 29
        targetSdk = 35
        versionCode = appVersionCode
        versionName = appVersionName

        buildConfigField(
            "String",
            "UPDATE_MANIFEST_URL",
            "\"https://github.com/kearcer/duel_link_bot/releases/download/android-deck-latest/android-deck-version.json\"",
        )
        buildConfigField(
            "String",
            "CARDS_DB_RAW_URL",
            "\"https://raw.githubusercontent.com/kearcer/duel_link_bot/master/ygocdb_cards.zip\"",
        )
        buildConfigField(
            "String",
            "SKILL_MAP_RAW_URL",
            "\"https://raw.githubusercontent.com/kearcer/duel_link_bot/master/skill_name_map.json\"",
        )
    }

    signingConfigs {
        create("release") {
            val ksPath = System.getenv("ANDROID_KEYSTORE_PATH")?.takeIf { it.isNotBlank() }
                ?: rootProject.file("keystore/dev-release.jks").absolutePath
            val ksFile = file(ksPath)
            if (ksFile.exists()) {
                storeFile = ksFile
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")?.takeIf { it.isNotBlank() } ?: "duellinks123"
                keyAlias = System.getenv("ANDROID_KEY_ALIAS")?.takeIf { it.isNotBlank() } ?: "duellinks"
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD")?.takeIf { it.isNotBlank() } ?: "duellinks123"
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            val relCfg = signingConfigs.findByName("release")
            if (relCfg?.storeFile?.exists() == true) {
                signingConfig = relCfg
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

// Share single-source-of-truth offline card database and skill map from repository root
val syncSharedAssets = tasks.register<Copy>("syncSharedAssets") {
    from(rootProject.file("../ygocdb_cards.zip"))
    from(rootProject.file("../skill_name_map.json"))
    into(layout.projectDirectory.dir("src/main/assets"))
}

tasks.named("preBuild") {
    dependsOn(syncSharedAssets)
}

dependencies {
    implementation(project(":core-automation"))
    implementation(project(":core-updater"))

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.ui)
    implementation(libs.androidx.ui.graphics)
    implementation(libs.androidx.ui.tooling.preview)
    implementation(libs.androidx.material3)

    testImplementation(libs.junit)
    testImplementation("org.json:json:20240303")
}
