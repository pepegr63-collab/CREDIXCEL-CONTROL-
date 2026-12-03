plugins {
    id("com.android.application")
}

android {
    namespace = "com.credixcel.adbenroller"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.credixcel.adbenroller"
        minSdk = 30
        targetSdk = 35
        versionCode = 10
        versionName = "0.4.1"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.annotation:annotation:1.9.1")
    implementation("com.github.MuntashirAkon:libadb-android:3.1.1")
    implementation("com.github.MuntashirAkon:sun-security-android:1.1")
    // Use the bundled Conscrypt provider for remote ADB/TLS instead of
    // bypassing Android's hidden-API restrictions process-wide.
    implementation("org.conscrypt:conscrypt-android:2.5.3")
}
