// XeFM Pocket: one Gradle project, this directory. Sources in src/main/
// (the Kotlin shell and the Python entry point), bundled files in resources/,
// everything build.sh stages and Gradle produces under build/.
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "XeFMPocket"
