plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val tunnelLibrary = file("libs/tunnel.aar")
if (!tunnelLibrary.exists()) {
    throw GradleException("Missing ${tunnelLibrary.path}: run android/tunnel/build.sh first, see android/README.md")
}

android {
    namespace = "local.library.reader"
    compileSdk = 35

    defaultConfig {
        applicationId = "local.library.reader"
        minSdk = 26
        targetSdk = 35
        versionCode = 8
        versionName = "1.6"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true }
    testOptions { unitTests.isReturnDefaultValues = true }
}

dependencies {
    // Built from android/tunnel, not stored in git
    implementation(files(tunnelLibrary))
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    testImplementation("junit:junit:4.13.2")
    // The Android jar's org.json is a stub in JVM unit tests
    testImplementation("org.json:json:20240303")
}
