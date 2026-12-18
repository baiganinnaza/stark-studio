// Stark для Rokid: плеер пакетов .stark на очках. Единственная зависимость — zxing core (QR-метка листа и QR Studio).
plugins {
    id("com.android.application")
}

android {
    namespace = "app.stark.rokid"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.stark.rokid"
        minSdk = 26
        targetSdk = 34
        versionCode = 13
        versionName = "0.3.0"
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // пилот: подписываем отладочным ключом, чтобы APK ставился без отдельного keystore
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation("com.google.zxing:core:3.5.3")  // чистая Java: поиск и чтение QR-метки
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")   // org.json Android'а недоступен в JVM-тестах
}

// Тестовый пакет из samples/ кладётся в assets: на очках сразу есть «Образец».
abstract class CopySample : DefaultTask() {
    @get:InputFile
    abstract val sample: RegularFileProperty

    @get:OutputDirectory
    abstract val outputDir: DirectoryProperty

    @TaskAction
    fun copy() {
        val out = outputDir.get().asFile
        out.mkdirs()
        sample.get().asFile.copyTo(File(out, "gearbox_module.stark"), overwrite = true)
    }
}

val copySample = tasks.register<CopySample>("copySampleStark") {
    sample.set(rootProject.layout.projectDirectory.file("../../samples/gearbox_module.stark"))
}

androidComponents {
    onVariants { variant ->
        variant.sources.assets?.addGeneratedSourceDirectory(copySample, CopySample::outputDir)
    }
}

tasks.withType<Test>().configureEach {
    systemProperty("stark.sample", rootProject.layout.projectDirectory.file("../../samples/gearbox_module.stark").asFile.path)
    systemProperty("stark.markerOut", layout.buildDirectory.dir("marker").get().asFile.path)
    // проверка против настоящей Studio: ./gradlew :app:testDebugUnitTest -Pstark.linkPair=http://<ip>:8041/s/<token>
    (project.findProperty("stark.linkPair") as String?)?.let { systemProperty("stark.linkPair", it) }
}
