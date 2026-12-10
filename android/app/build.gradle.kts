plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.agytavern.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.agytavern.app"
        minSdk = 24
        targetSdk = 34
        versionCode = 50
        versionName = "0.5.0"

        ndk {
            // arm64-v8a covers 99%+ modern Android devices (~18MB APK).
            // Pass -PincludeArm32=true to Gradle for older 32-bit devices.
            abiFilters += "arm64-v8a"
            if (project.findProperty("includeArm32") == "true") {
                abiFilters += "armeabi-v7a"
            }
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = false
            // Sign with debug key by default so GitHub Actions release APK is directly installable
            signingConfig = signingConfigs.getByName("debug")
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
        // AGY-Tavern is 100% pure Python stdlib — zero pip packages required!
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.1")
    implementation("androidx.webkit:webkit:1.11.0")
}
