// Engine jars are ~100MB each. storage.googleapis.com is only a few KB/s
// here, and Gradle re-fetches them when the repository URL changes. Prefer
// copies already in the local Gradle cache (see seed-flutter-maven).
val flutterEngineMaven = rootProject.layout.projectDirectory.dir("flutter-maven").asFile

allprojects {
    repositories {
        if (flutterEngineMaven.isDirectory) {
            maven { url = uri(flutterEngineMaven) }
        }
        google()
        mavenCentral()
    }
}

val newBuildDir: Directory =
    rootProject.layout.buildDirectory
        .dir("../../build")
        .get()
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}
subprojects {
    project.evaluationDependsOn(":app")
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
