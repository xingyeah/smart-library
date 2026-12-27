// Hands the prebuilt tunnel.aar to the other modules; an Android library cannot depend on the file itself.
plugins { id("maven-publish") }

val tunnelLibrary = file("tunnel.aar")
if (!tunnelLibrary.exists()) {
    throw GradleException("Missing ${tunnelLibrary.path}: run android/tunnel/build.sh first, see android/README.md")
}

configurations.create("default")
artifacts.add("default", tunnelLibrary)

publishing {
    publications {
        register<MavenPublication>("release") { artifact(tunnelLibrary) }
    }
}
