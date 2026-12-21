plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.agytavern.app"
    compileSdk = 34

    val envVersionCode = System.getenv("ANDROID_VERSION_CODE")?.toIntOrNull()
    val envVersionName = System.getenv("ANDROID_VERSION_NAME")?.takeIf { it.isNotBlank() }
    val ksPath = System.getenv("ANDROID_KEYSTORE_PATH")?.takeIf { it.isNotBlank() }
    val ksPassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")?.takeIf { it.isNotBlank() }
    val ksAlias = System.getenv("ANDROID_KEY_ALIAS")?.takeIf { it.isNotBlank() } ?: "agytavern"
    val ksKeyPassword = System.getenv("ANDROID_KEY_PASSWORD")?.takeIf { it.isNotBlank() } ?: ksPassword
    val hasReleaseSigning = ksPath != null && ksPassword != null && file(ksPath).exists()

    defaultConfig {
        applicationId = "com.agytavern.app"
        minSdk = 24
        targetSdk = 34
        versionCode = envVersionCode ?: 80
        versionName = envVersionName ?: "0.8.0"

        ndk {
            // arm64-v8a covers 99%+ modern Android devices (~18MB APK).
            // Pass -PincludeArm32=true to Gradle for older 32-bit devices.
            abiFilters += "arm64-v8a"
            if (project.findProperty("includeArm32") == "true") {
                abiFilters += "armeabi-v7a"
            }
        }
    }

    signingConfigs {
        if (hasReleaseSigning) {
            create("release") {
                storeFile = file(ksPath!!)
                storePassword = ksPassword
                keyAlias = ksAlias
                keyPassword = ksKeyPassword
            }
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = false
            // Use permanent release keystore when configured (enables lossless in-place APK upgrades);
            // fall back to debug key only for unconfigured local dev builds.
            signingConfig = if (hasReleaseSigning) {
                signingConfigs.getByName("release")
            } else {
                signingConfigs.getByName("debug")
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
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
}

chaquopy {
    defaultConfig {
        version = "3.11"
        // v0.8.0: pure-Python lightweight HTML/CSS parser wheels only (zero native build risk).
        // Dynamic JS / webView challenges bridge directly to Android native WebView.
        pip {
            install("beautifulsoup4==4.12.3")
            install("soupsieve==2.6")
            install("certifi==2024.8.30")
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.core:core-splashscreen:1.0.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.1")
    implementation("androidx.webkit:webkit:1.11.0")
}
