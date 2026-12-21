plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "dev.rileyboughner.warp"
    compileSdk = 34

    // Same stable launcher keystore as Boner (values in
    // ~/.gradle/gradle.properties, never in this repo) so updates
    // install over previous builds.
    signingConfigs {
        create("launcher") {
            val storeFileProp = project.findProperty("LAUNCHER_STORE_FILE") as? String
                ?: throw GradleException("Missing LAUNCHER_STORE_FILE in ~/.gradle/gradle.properties")
            val storePasswordProp = project.findProperty("LAUNCHER_STORE_PASSWORD") as? String
                ?: throw GradleException("Missing LAUNCHER_STORE_PASSWORD in ~/.gradle/gradle.properties")
            val keyAliasProp = project.findProperty("LAUNCHER_KEY_ALIAS") as? String
                ?: throw GradleException("Missing LAUNCHER_KEY_ALIAS in ~/.gradle/gradle.properties")
            val keyPasswordProp = project.findProperty("LAUNCHER_KEY_PASSWORD") as? String
                ?: throw GradleException("Missing LAUNCHER_KEY_PASSWORD in ~/.gradle/gradle.properties")
            storeFile = file(storeFileProp)
            storePassword = storePasswordProp
            keyAlias = keyAliasProp
            keyPassword = keyPasswordProp
        }
    }

    defaultConfig {
        applicationId = "dev.rileyboughner.warp"
        minSdk = 29
        targetSdk = 34
        versionCode = 10
        versionName = "0.7.1"

        // Loom CalDAV app password, baked at build time from the
        // environment (never committed), same pattern as Boner.
        buildConfigField(
            "String",
            "HA_TOKEN",
            "\"${(System.getenv("LAUNCHER_HA_TOKEN") ?: "").replace("\"", "\\\"")}\"",
        )
        buildConfigField(
            "String",
            "LOOM_APP_PASSWORD",
            "\"${(System.getenv("LAUNCHER_LOOM_APP_PASSWORD") ?: "").replace("\"", "\\\"")}\"",
        )
    }

    buildTypes {
        debug {
            signingConfig = signingConfigs.getByName("launcher")
        }
        release {
            signingConfig = signingConfigs.getByName("launcher")
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.09.03")
    implementation(composeBom)
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-compose:1.9.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.1")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
}
