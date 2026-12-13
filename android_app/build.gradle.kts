// Build with build.sh, which stages what this file reads from build/ first:
//   build/stage/jniLibs/<abi>/  the native programs and libraries (stage_native.sh)
//   build/stage/python/         the xefm and puikit packages
import java.util.Properties

plugins {
    id("com.android.application") version "8.13.2"
    id("org.jetbrains.kotlin.android") version "2.4.21"
    id("com.chaquo.python") version "17.2.0"
}

// The release signing key: a properties file kept out of the repository
// (storeFile, storePassword, keyAlias, keyPassword), android_app/keystore.properties
// or the file POCKET_KEYSTORE_PROPERTIES names. Without one, a release build
// comes out unsigned. storeFile is relative to the properties file.
val keystoreProperties: File = System.getenv("POCKET_KEYSTORE_PROPERTIES")?.let { file(it) }
    ?: file("keystore.properties")
val releaseKey: Properties? = keystoreProperties.takeIf { it.isFile }?.let { f ->
    Properties().apply { f.inputStream().use { load(it) } }
}

// The version is XeFM's: __version__ in xefm/__init__.py, the one literal
// every other build reads too. versionCode is worked out from it, since
// Android (and Google Play) take an update only with a higher one:
// X.Y.Z -> XXYYZZSS, where SS orders the pre-releases of X.Y.Z below it -
// .devN 0-19, aN 20-39, bN 40-59, rcN 60-79, the release itself 99.
// 1.19.0rc2 -> 1190062, 1.19.0 -> 1190099.
val xefmVersion: String = Regex("""^__version__\s*=\s*"([^"]+)"""", RegexOption.MULTILINE)
    .find(file("../xefm/__init__.py").readText())?.groupValues?.get(1)
    ?: error("no __version__ in xefm/__init__.py")

fun versionCodeOf(version: String): Int {
    val m = Regex("""(\d+)\.(\d+)\.(\d+)(?:(\.dev|a|b|rc)(\d+))?""").matchEntire(version)
        ?: error("versionCode: cannot read XeFM version $version")
    val (x, y, z) = m.groupValues.subList(1, 4).map { it.toInt() }
    val n = m.groupValues[5].ifEmpty { "0" }.toInt()
    require(y < 100 && z < 100 && n < 20) { "versionCode: $version does not fit XXYYZZSS" }
    val slot = when (m.groupValues[4]) {
        ".dev" -> n
        "a" -> 20 + n
        "b" -> 40 + n
        "rc" -> 60 + n
        else -> 99
    }
    return ((x * 100 + y) * 100 + z) * 100 + slot
}

android {
    namespace = "dev.xefm.pocket"
    compileSdk = 36
    defaultConfig {
        applicationId = "dev.xefm.pocket"
        minSdk = 29  // Typeface.CustomFallbackBuilder
        targetSdk = 36
        versionCode = versionCodeOf(xefmVersion)
        versionName = xefmVersion
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
        manifestPlaceholders["appLabel"] = "XeFM"
    }
    signingConfigs {
        if (releaseKey != null) {
            create("release") {
                storeFile = keystoreProperties.parentFile.resolve(releaseKey.getProperty("storeFile"))
                storePassword = releaseKey.getProperty("storePassword")
                keyAlias = releaseKey.getProperty("keyAlias")
                keyPassword = releaseKey.getProperty("keyPassword")
            }
        }
    }
    buildTypes {
        // A debug build is its own app, dev.xefm.pocket.debug: it is signed
        // with the machine's debug key, and Android keeps one signature per
        // package across every user on a device, so a debug build left under
        // the release's name made the Release APK fail to install with
        // INSTALL_FAILED_UPDATE_INCOMPATIBLE - unseen when it sat in another
        // user than the one installing. With its own name the two sit side by
        // side, each with its own data.
        getByName("debug") {
            applicationIdSuffix = ".debug"
            manifestPlaceholders["appLabel"] = "XeFM (debug)"
        }
        getByName("release") {
            if (releaseKey != null) signingConfig = signingConfigs.getByName("release")
        }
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

dependencies {
    // A foldable's hinge and posture (WindowInfoTracker); the -java artifact
    // gives the callback API, so no coroutines.
    implementation("androidx.window:window:1.3.0")
    implementation("androidx.window:window-java:1.3.0")
    implementation("androidx.core:core:1.8.0")   // the listener's Consumer
}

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
