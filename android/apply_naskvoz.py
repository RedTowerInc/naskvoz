#!/usr/bin/env python3
"""Naskvoz Android 0.5.0: HTTP diagnostics and negotiated TLS screening and cached validation on GPL ByeByeDPI."""
from pathlib import Path
import re
root=Path("app")
java=root/"src/main/java/io/github/romanvht/byedpi"
def edit(p,old,new):
    s=p.read_text()
    if s.count(old)!=1: raise RuntimeError(f"Unexpected upstream source in {p}: {old[:100]}")
    p.write_text(s.replace(old,new,1))
gradle=root/"build.gradle.kts"
edit(gradle,'applicationId = "io.github.romanvht.byedpi"','applicationId = "io.github.redtowerinc.naskvoz"')
edit(gradle,'versionCode = 1820','versionCode = 5')
edit(gradle,'versionName = "1.8.2"','versionName = "0.5.0"')
for p in (root/"src/main/res").glob("values*/strings.xml"):
    s=p.read_text()
    s=re.sub(r'(<string name="app_name">).*?(</string>)',r'\1Насквозь\2',s)
    p.write_text(s)
# Keep the normal upstream manual test flow; add explicit auto search plans.
settings=java/"data/TestSettings.kt"
edit(settings,'    val requestLimit: Int,','''    val requestLimit: Int,
    val strictTls: Boolean = false,
    val stopOnSuccess: Boolean = false,''')
result=java/"data/TestResult.kt"
edit(result,'    val totalCount: Int\n','    val totalCount: Int,\n    val elapsedMs: Long = Long.MAX_VALUE\n')
svc=java/"services/TestService.kt"
edit(svc,'        private val resultsLock = Any()','''        private val resultsLock = Any()
        @Volatile var autoPlan: TestSettings? = null''')
edit(svc,'    private fun loadSettings(): TestSettings {\n','''    private fun loadSettings(): TestSettings {
        autoPlan?.let { return it }
''')
edit(svc,'SiteCheckUtils(host, configuration.port).checkSitesAsync(', 'SiteCheckUtils(host, configuration.port, settings.strictTls).checkSitesAsync(')
edit(svc,'onSiteChecked = { site, successCount, countRequests ->','onSiteMeasured = { site, successCount, countRequests, elapsedMs ->')
edit(svc,'strategy.siteResults.add(SiteResult(site, successCount, countRequests))','strategy.siteResults.add(SiteResult(site, successCount, countRequests, elapsedMs))')
edit(svc,'                    currentStrategy = null\n                    delay(options.delaySec * 500L)','''                    currentStrategy = null
                    if (options.stopOnSuccess && strategy.totalRequests > 0 &&
                        strategy.successCount == strategy.totalRequests) break
                    delay(options.delaySec * 500L)''')
site=java/"utility/SiteCheckUtils.kt"
edit(site,'    private val proxyPort: Int\n','    private val proxyPort: Int,\n    private val strictTls: Boolean = false\n')
edit(site,'        onSiteChecked: (suspend (String, Int, Int) -> Unit)? = null','''        onSiteMeasured: (suspend (String, Int, Int, Long) -> Unit)? = null,
        onSiteChecked: (suspend (String, Int, Int) -> Unit)? = null''')
edit(site,'                        val successCount = checkSiteAccess(site, requestsCount, requestTimeout)','''                        val started = System.nanoTime()
                        val successCount = checkSiteAccess(site, requestsCount, requestTimeout)
                        val elapsed = (System.nanoTime() - started) / 1_000_000L''')
edit(site,'                            onSiteChecked?.invoke(site, successCount, requestsCount)','''                            onSiteChecked?.invoke(site, successCount, requestsCount)
                            onSiteMeasured?.invoke(site, successCount, requestsCount, elapsed)''')
edit(site,'val proxy = Proxy(Proxy.Type.SOCKS, InetSocketAddress(proxyIp, proxyPort))','val proxy = if (proxyPort == 0) Proxy.NO_PROXY else Proxy(Proxy.Type.SOCKS, InetSocketAddress(proxyIp, proxyPort))')
edit(site,'connection.instanceFollowRedirects = true','''connection.instanceFollowRedirects = true
                if (strictTls && connection is javax.net.ssl.HttpsURLConnection) {
                    val version = if (requestsCount == 1) "negotiated" else if (attempt % 2 == 0) "TLSv1.3" else "TLSv1.2"
                    if (version != "negotiated")
                        connection.sslSocketFactory = NaskvozTlsFactory(connection.sslSocketFactory, version)
                    connection.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36")
                    connection.setRequestProperty("Accept", "text/html,application/json,image/*,*/*;q=0.8")
                    Log.i("SiteChecker", "TLS requested=$version for $site")
                    connection.setRequestProperty("Accept-Encoding", "identity")
                    connection.useCaches = false
                }''')
edit(site,'val limit = if (declaredLength > 0) declaredLength else 1024L * 1024','val limit = if (strictTls) { if (declaredLength > 0) minOf(declaredLength, 65536L) else 65536L } else { if (declaredLength > 0) declaredLength else 1024L * 1024 }')
edit(site,'if (declaredLength <= 0L || actualLength >= declaredLength) {','''val cdnProbe = url.host.endsWith(".googlevideo.com") && url.path == "/"
                val finalUrl = connection.url
                val finalHost = finalUrl.host.lowercase()
                val isYoutube = url.host == "www.youtube.com"
                val expectedHost = if (isYoutube) finalHost == "youtube.com" || finalHost.endsWith(".youtube.com") && !finalHost.startsWith("consent.")
                    else finalHost == url.host
                val enough = responseCode == 204 || (actualLength > 0 &&
                    (declaredLength <= 0L || actualLength >= minOf(declaredLength, 65536L)))
                val strictOk = finalUrl.protocol == "https" && expectedHost &&
                    (if (cdnProbe) responseCode in listOf(200, 204, 400, 403, 404)
                    else responseCode in 200..299 && enough && (!isYoutube || actualLength >= 1024))
                if (strictTls) Log.i("NaskvozProbe", "url=$site code=$responseCode finalHost=$finalHost type=" +
                    connection.contentType + " declared=$declaredLength bytes=$actualLength ok=$strictOk")
                if (if (strictTls) strictOk else declaredLength <= 0L || actualLength >= declaredLength) {''')
(java/"utility/NaskvozTlsFactory.kt").write_text('''package io.github.romanvht.byedpi.utility

import java.net.InetAddress
import java.net.Socket
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

internal class NaskvozTlsFactory(private val delegate: SSLSocketFactory, private val version: String) : SSLSocketFactory() {
    private fun configure(socket: Socket): Socket {
        val tls = socket as SSLSocket
        tls.enabledProtocols = arrayOf(version)
        return tls
    }
    override fun getDefaultCipherSuites(): Array<String> = delegate.defaultCipherSuites
    override fun getSupportedCipherSuites(): Array<String> = delegate.supportedCipherSuites
    override fun createSocket(): Socket = configure(delegate.createSocket())
    override fun createSocket(s: Socket, host: String, port: Int, autoClose: Boolean): Socket =
        configure(delegate.createSocket(s, host, port, autoClose))
    override fun createSocket(host: String, port: Int): Socket = configure(delegate.createSocket(host, port))
    override fun createSocket(host: String, port: Int, local: InetAddress, localPort: Int): Socket =
        configure(delegate.createSocket(host, port, local, localPort))
    override fun createSocket(host: InetAddress, port: Int): Socket = configure(delegate.createSocket(host, port))
    override fun createSocket(host: InetAddress, port: Int, local: InetAddress, localPort: Int): Socket =
        configure(delegate.createSocket(host, port, local, localPort))
}
''')
# Log response codes before reading bodies, including failures and redirects.
edit(site, 'val responseCode = connection.responseCode', '''val responseCode = connection.responseCode
                if (strictTls) Log.i("NaskvozProbe", "headers url=$site code=$responseCode finalHost=" +
                    connection.url.host + " locationHost=" +
                    runCatching { URL(connection.url, connection.getHeaderField("Location")).host }.getOrNull())''')
edit(site, 'Log.e("SiteChecker", "Error accessing $site: ${e.message}")', 'Log.e("SiteChecker", "Error accessing $site: ${e.javaClass.simpleName}: ${e.message}")')
# Fail fast on the first failed request in an all-or-nothing confirmation.
edit(site, 'repeat(requestsCount) { attempt ->', 'for (attempt in 0 until requestsCount) {')
edit(site, 'connection?.disconnect()\n            }\n        }', 'connection?.disconnect()\n            }\n            if (strictTls && requestsCount > 1 && responseCount <= attempt) break\n        }')
# Single engine, host scopes on every strategy group; keep TCP only and direct fallback.
(java/"utility/NaskvozMix.kt").write_text('''package io.github.romanvht.byedpi.utility

import android.content.Context
import android.os.Build
import io.github.romanvht.byedpi.data.StrategyResult
import io.github.romanvht.byedpi.data.TestSettings
import io.github.romanvht.byedpi.services.TestService
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withContext
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.Dispatchers

internal object NaskvozMix {
    data class Family(val name: String, val domains: String, val sites: List<String>)
    data class Candidate(val command: String, val latency: Long)
    const val CACHE = "naskvoz_confirmed_mix_v5"
    const val CACHE_SITES = "naskvoz_confirmed_sites_v5"
    const val CONTROL = "https://example.com/"
    val families = listOf(
        Family("YouTube", "youtube.com youtu.be youtubei.googleapis.com youtube.googleapis.com ytimg.com ggpht.com",
            listOf("https://www.youtube.com/", "https://www.youtube.com/watch?v=jNQXAC9IVRw")),
        Family("CDN", "googlevideo.com",
            listOf("https://redirector.googlevideo.com/")),
        Family("Discord", "discord.com discord.gg discordapp.com discordapp.net discord.media discordstatus.com",
            listOf("https://discord.com/api/v10/gateway", "https://cdn.discordapp.com/embed/avatars/0.png"))
    )
    val sites = families.flatMap { it.sites }
    val allSites = sites + CONTROL
    val requiredSites = families.filter { it.name != "CDN" }.flatMap { it.sites }
    data class Selection(val command: String, val verifiedSites: List<String>)
    fun savedSites(context: Context): List<String> = context.getPreferences().getString(CACHE_SITES, "")
        .orEmpty().split("|").filter { it in allSites }
    fun validSites(urls: List<String>): Boolean = families[0].sites.all { it in urls }
    fun label(urls: List<String>): String {
        val verified = families.filter { f -> f.sites.all { it in urls } }.joinToString(", ") { it.name }
        return "HTTPS: $verified" + if (families[1].sites.all { it in urls }) " · CDN HTTPS" else " · Видео не проверено"
    }
    private fun routeFor(family: Family, command: String): String =
        scoped(command, family.domains) + " --auto=none"
    private val allDomains = families.joinToString(" ") { it.domains }

    // Restrict every group, including upstream retry groups, to its own domains.
    // The bundled commands have no global host/port/TTL options.
    internal fun scoped(command: String, domains: String): String {
        val args = shellSplit(command)
        val output = mutableListOf<String>()
        fun addScope() {
            output.add("--proto=t")
            output.add("--hosts")
            output.add("\\":" + domains + "\\"")
        }
        addScope()
        for (arg in args) {
            if (arg.startsWith("-A") || arg.startsWith("--auto=")) {
                output.add(arg)
                addScope()
            } else if (!arg.matches(Regex("-a[0-9]+"))) {
                output.add("\\"" + arg.replace("\\\\", "\\\\\\\\").replace("\\"", "\\\\\\"") + "\\"")
            }
        }
        return output.joinToString(" ")
    }
    private fun mix(commands: List<String>): String =
        commands.zip(families).joinToString(" --auto=none ") { (command, family) ->
            scoped(command, family.domains)
        } + " --auto=none"

    private fun good(row: StrategyResult, urls: List<String>, count: Int): Boolean =
        row.isCompleted && urls.all { url ->
            row.siteResults.any { it.site == url && it.totalCount == count && it.successCount == count }
        }

    private suspend fun scan(context: Context, commands: List<String>, urls: List<String>,
                             count: Int, stopOnSuccess: Boolean = false): List<StrategyResult> {
        if (commands.isEmpty()) return emptyList()
        check(!TestService.isRunning)
        TestService.autoPlan = TestSettings(urls, commands.distinct(), "127.0.0.1", 1080,
            0, count, 5L, urls.size.coerceAtMost(6), strictTls = true, stopOnSuccess = stopOnSuccess)
        try {
            val oldRun = TestService.state.value.runId
            TestService.start(context)
            val result = withTimeout(30 * 60 * 1000L) {
                TestService.state.first { !it.isRunning && (it.runId != oldRun || it.failed) }
            }
            check(!result.failed && !result.wasInterrupted) { "Поиск прерван" }
            return result.strategies
        } finally {
            TestService.stop()
            withContext(NonCancellable) {
                withTimeout(15_000L) { TestService.awaitStopped() }
            }
            TestService.autoPlan = null
        }
    }

    suspend fun find(context: Context, force: Boolean, status: (String) -> Unit): Selection? {
        require(Build.VERSION.SDK_INT >= 29) { "Для проверки TLS 1.3 нужен Android 10 или новее" }
        val prefs = context.getPreferences()
        if (!force) {
            val saved = prefs.getString(CACHE, null)
            val urls = savedSites(context)
            if (!saved.isNullOrBlank() && validSites(urls)) {
                status("Проверка сохранённого MIX…")
                if (scan(context, listOf(saved), urls, 2, true).any { good(it, urls, 2) })
                    return Selection(saved, urls)
            }
        }
        status("Контроль сети…")
        val direct = SiteCheckUtils("127.0.0.1", 0, true).checkSitesAsync(
            listOf(CONTROL) + families[0].sites, 2, 5L, 3, false)
        val control = if (direct.firstOrNull { it.first == CONTROL }?.second == 2) listOf(CONTROL) else emptyList()
        val profiles = withContext(Dispatchers.IO) {
            context.assets.open("proxytest_strategies.list").bufferedReader().useLines { lines ->
                lines.map { it.trim().replace("{sni}", "google.com") }.filter { it.isNotEmpty() }.distinct().toList()
            }
        }
        val selected = mutableMapOf<String, String>()
        val rejected = mutableSetOf<Pair<String, String>>()
        val screened = mutableMapOf<String, StrategyResult>()
        val searchProfiles = profiles
        for ((batch, subset) in searchProfiles.chunked(6).withIndex()) {
            val pending = families.filter { it.name !in selected }
            if (pending.isEmpty()) break
            status("Поиск: " + (batch * 6 + 1) + "–" + minOf((batch+1)*6, searchProfiles.size) + "/" + searchProfiles.size)
            val source = subset.associateBy { scoped(it, allDomains) + " --auto=none" }
            val rows = scan(context, source.keys.toList(), pending.flatMap { it.sites }, 1)
            for (row in rows) source[row.command]?.let { screened[it] = row }
            for (family in pending) {
                val candidates = screened.entries.filter { good(it.value, family.sites, 1) && (family.name to it.key) !in rejected }
                    .sortedWith(compareBy<Map.Entry<String, StrategyResult>> {
                        it.value.siteResults.filter { site -> site.site in family.sites }.maxOf { site -> site.elapsedMs }
                    }.thenBy { shellSplit(it.key).size })
                    .take(2).map { it.key }
                if (candidates.isEmpty()) continue
                status("Подтверждение " + family.name + "…")
                val lookup = candidates.associateBy { routeFor(family, it) }
                val verified = scan(context, lookup.keys.toList(), family.sites, 6, true)
                for (row in verified.filter { it.isCompleted }) {
                    val original = lookup[row.command] ?: continue
                    if (good(row, family.sites, 6)) {
                        selected[family.name] = original
                        break
                    }
                    rejected.add(family.name to original)
                }
            }
            if ("YouTube" in selected) {
                val available = families.filter { it.name in selected }
                val routes = families.mapNotNull { f ->
                    val cmd = selected[f.name] ?: if (f.name == "CDN") selected["YouTube"] else null
                    cmd?.let { scoped(it, f.domains) }
                }.joinToString(" --auto=none ") + " --auto=none"
                val urls = available.flatMap { it.sites } + control
                status("Контроль YouTube и MIX…")
                if (scan(context, listOf(routes), urls, 2, true).any { good(it, urls, 2) })
                    return Selection(routes, urls)
                // A bad optional route must not prevent a verified YouTube-only configuration.
                val youtube = selected.getValue("YouTube")
                val youtubeRoutes = scoped(youtube, families[0].domains + " googlevideo.com") + " --auto=none"
                val youtubeUrls = families[0].sites + control
                if (scan(context, listOf(youtubeRoutes), youtubeUrls, 2, true).any { good(it, youtubeUrls, 2) })
                    return Selection(youtubeRoutes, youtubeUrls)
                rejected.add("YouTube" to youtube)
                selected.remove("YouTube")
            }
        }
        return null
    }
}
''')
# Main activity: retain existing controls and manual diagnostics, add auto + force search.
main=java/"activities/MainActivity.kt"
edit(main,'import kotlinx.coroutines.launch','''import kotlinx.coroutines.launch
import kotlinx.coroutines.Job
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.collect''')
edit(main,'private lateinit var historyUtils: HistoryUtils','''private lateinit var historyUtils: HistoryUtils
    private var autoJob: Job? = null''')
edit(main,'AppStatus.Halted -> start()','''AppStatus.Halted -> if (autoJob?.isActive == true) {
                    autoJob?.cancel()
                    TestService.stop()
                } else autoStart()''')
edit(main,'        binding.statusButtonCard.setOnFocusChangeListener','''        binding.statusButtonCard.setOnLongClickListener {
            if (appStatus.first == AppStatus.Halted && autoJob?.isActive != true && !TestService.isRunning) {
                autoStart(force = true)
            }
            true
        }
        binding.statusButtonCard.setOnFocusChangeListener''')
edit(main,'            this.start()','            this.autoStart()')
edit(main,'        unregisterReceiver(receiver)','        autoJob?.cancel()\n        unregisterReceiver(receiver)')
edit(main,'    private fun start() {','''    private fun autoStart(force: Boolean = false) {
        if (TestService.isRunning || autoJob?.isActive == true) return
        val prefs = getPreferences()
        autoJob = lifecycleScope.launch {
            var phase = "Подбор"
            val progress = launch {
                TestService.state.collect { state ->
                    if (state.isRunning && state.currentStrategy > 0) {
                        binding.statusText.text = "$phase: " + state.currentStrategy + "/" + state.strategies.size
                    }
                }
            }
            try {
                prefs.edit(commit = true) {
                    putBoolean("byedpi_enable_cmd_settings", true)
                    putString("byedpi_mode", "vpn")
                    putString("byedpi_proxy_ip", "127.0.0.1")
                    putString("byedpi_proxy_port", "1080")
                    putString("applist_type", "disable")
                }
                val selection = NaskvozMix.find(this@MainActivity, force) {
                    phase = it
                    binding.statusText.text = it
                }
                if (selection == null) {
                    binding.statusText.text = "YouTube: рабочий профиль не найден"
                    return@launch
                }
                prefs.edit(commit = true) {
                    putString("byedpi_cmd_args", selection.command)
                    putString("naskvoz_pending_sites", selection.verifiedSites.joinToString("|"))
                }
                updateStrategyButton()
                binding.statusText.text = "MIX подтверждён. Запуск…"
                start()
            } catch (e: CancellationException) {
                binding.statusText.text = "Подбор остановлен"
                throw e
            } catch (e: Exception) {
                Log.e(TAG, "MIX scan failed", e)
                binding.statusText.text = e.message ?: "Ошибка подбора"
            } finally {
                progress.cancel()
                TestService.stop()
            }
        }
    }

    private fun startVerifiedVpn() {
        lifecycleScope.launch {
            val prefs = getPreferences()
            val command = prefs.getCmdArgs()
            if (!ServiceManager.waitStart(this@MainActivity, Mode.VPN)) {
                binding.statusText.text = "Не удалось запустить VPN"
                return@launch
            }
            binding.statusText.text = "Контроль MIX…"
            val urls = prefs.getString("naskvoz_pending_sites", "").orEmpty().split("|").filter { it in NaskvozMix.allSites }
            val results = SiteCheckUtils("127.0.0.1", 1080, true).checkSitesAsync(
                urls, 2, 5L, 5, false)
            if (NaskvozMix.validSites(urls) && results.all { it.second == 2 } && appStatus.first == AppStatus.Running) {
                prefs.edit(commit = true) {
                    putString(NaskvozMix.CACHE, command)
                    putString(NaskvozMix.CACHE_SITES, urls.joinToString("|"))
                }
                binding.statusText.text = NaskvozMix.label(urls)
                Toast.makeText(this@MainActivity, NaskvozMix.label(urls) + ". Проверьте видео в YouTube.", Toast.LENGTH_LONG).show()
            } else {
                ServiceManager.waitStop()
                if (prefs.getString(NaskvozMix.CACHE, null) == command)
                    prefs.edit { remove(NaskvozMix.CACHE) }
                binding.statusText.text = "MIX не прошёл контроль после запуска"
            }
        }
    }

    private fun start() {''')
# Both permission success and already-authorized start go through post-start verification.
p=main.read_text()
needle='ServiceManager.start(this, Mode.VPN)'
assert p.count(needle)==2
main.write_text(p.replace(needle,'startVerifiedVpn()'))
# Keep the verification label across activity resumes and service broadcasts.
edit(main, 'binding.statusText.setText(R.string.vpn_connected)', '''val verified = NaskvozMix.savedSites(this)
                        binding.statusText.text = if (NaskvozMix.validSites(verified) &&
                            preferences.getString(NaskvozMix.CACHE, null) == preferences.getCmdArgs())
                            NaskvozMix.label(verified) else "VPN запущен · YouTube не подтверждён"''')
# Use the active network DNS rather than forcing a public resolver when available.
edit(main, 'val prefs = getPreferences()\n        autoJob = lifecycleScope.launch {', '''val prefs = getPreferences()
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as android.net.ConnectivityManager
        val dns = cm.getLinkProperties(cm.activeNetwork)?.dnsServers
            ?.firstOrNull { it is java.net.Inet4Address }?.hostAddress
        if (dns != null) prefs.edit(commit = true) { putString("dns_ip", dns) }
        autoJob = lifecycleScope.launch {''')
print("Naskvoz Android 0.5 MIX patch applied")
