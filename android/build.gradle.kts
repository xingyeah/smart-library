plugins {
    id("com.android.application") version "8.7.3" apply false
    id("com.android.library") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.21" apply false
}

/** The modules that KOReader gets, see embedded/build.gradle.kts. */
val koreaderModules = listOf("tunnel", "library", "embedded")
val koreaderRepository = project(":embedded").layout.buildDirectory.dir("repo")

subprojects {
    group = "local.library"
    version = "1.0"
    plugins.withId("maven-publish") {
        extensions.configure<PublishingExtension> {
            repositories {
                maven {
                    name = "koreader"
                    url = uri(koreaderRepository)
                }
            }
        }
    }
}

tasks.register("publishForKoreader") {
    dependsOn(koreaderModules.map { ":$it:publishReleasePublicationToKoreaderRepository" })
}
