// Build with build.sh, which stages what this file reads from build/ first:
//   build/stage/jniLibs/<abi>/  the native programs and libraries (stage_native.sh)
//   build/stage/python/         the xefm and puikit packages
plugins {
    id("com.android.application") version "8.13.2"
    id("org.jetbrains.kotlin.android") version "2.4.21"
    id("com.chaquo.python") version "17.2.0"
}

android {
    namespace = "dev.xefm.pocket"
    compileSdk = 35
    defaultConfig {
        applicationId = "dev.xefm.pocket"
        minSdk = 29  // Typeface.CustomFallbackBuilder
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }
    sourceSets {
        getByName("main") {
            jniLibs.srcDir(layout.buildDirectory.dir("stage/jniLibs"))
        }
    }
    packaging {
        // Extract native libraries to nativeLibraryDir: the ssh client ships
        // as libssh.so there, the one place an app may execute files from.
        jniLibs { useLegacyPackaging = true }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin { jvmToolchain(17) }

chaquopy {
    defaultConfig {
        version = "3.13"
        buildPython(System.getenv("POCKET_BUILD_PYTHON") ?: "python3.13")
        // Fonts are opened by path (Python measures them, the View draws them).
        extractPackages("puikit", "xefm")
        pip {
            // XeFM's requirements.txt, minus what does not apply on Android
            // (boto3 left out for now).
            install("pygments")
            // watchdog ships its pure-Python Linux build only as a manylinux
            // x86_64 wheel; resources/wheels/ has the same files retagged
            // py3-none-any, found by name for every ABI.
            options("--find-links", file("resources/wheels").absolutePath)
            install("watchdog==7.1.1")
            install("pillow")
            install("libarchive-c")
            install("pymigemo==0.0.1")
            install("doc-files>=0.2.0")
            install("similar-files>=0.6.0")
        }
    }
    sourceSets {
        getByName("main") {
            srcDir(layout.buildDirectory.dir("stage/python"))
        }
    }
}
