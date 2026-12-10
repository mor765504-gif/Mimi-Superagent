plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
}

val paymentAppLinkHost = providers.gradleProperty("mimiPaymentAppLinkHost")
    .orElse("payment-handoff.invalid")

android {
    namespace = "com.mimi.android.agent"
    compileSdk = 35
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = "com.mimi.android.agent"
        // Android 12+ (API 31) minimum; Android 14+/15 (API 34/35) recommended.
        minSdk = 31
        targetSdk = 35
        versionCode = 1800
        versionName = "1.8.0"
        manifestPlaceholders["paymentAppLinkHost"] = paymentAppLinkHost.get()
        resValue("string", "payment_app_link_host", paymentAppLinkHost.get())
    }

    buildTypes {
        release {
            isMinifyEnabled = false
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
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons.core)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.kotlinx.coroutines.android)

    testImplementation(libs.junit4)
    testImplementation(libs.org.json)
}
