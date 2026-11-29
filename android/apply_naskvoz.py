#!/usr/bin/env python3
"""Naskvoz Android experimental adaptation of ByeByeDPI (GPL-3.0)."""
from pathlib import Path
import re
root=Path("app")
java=root/"src/main/java/io/github/romanvht/byedpi"
def edit(p,old,new):
    s=p.read_text()
    if s.count(old)!=1: raise RuntimeError(f"Unexpected upstream source in {p}: {old[:80]}")
    p.write_text(s.replace(old,new,1))
gradle=root/"build.gradle.kts"
edit(gradle,'applicationId = "io.github.romanvht.byedpi"','applicationId = "io.github.redtowerinc.naskvoz"')
edit(gradle,'versionCode = 1820','versionCode = 1')
edit(gradle,'versionName = "1.8.2"','versionName = "0.1.0"')
for p in (root/"src/main/res").glob("values*/strings.xml"):
    s=p.read_text()
    s=re.sub(r'(<string name="app_name">).*?(</string>)',r'\1Насквозь\2',s)
    p.write_text(s)
site=java/"utility/SiteCheckUtils.kt"
edit(site,'val proxy = Proxy(Proxy.Type.SOCKS, InetSocketAddress(proxyIp, proxyPort))','val proxy = if (proxyPort == 0) Proxy.NO_PROXY else Proxy(Proxy.Type.SOCKS, InetSocketAddress(proxyIp, proxyPort))')
edit(site,'connection.instanceFollowRedirects = true','connection.instanceFollowRedirects = false')
edit(site,'val limit = if (declaredLength > 0) declaredLength else 1024L * 1024','val limit = if (declaredLength > 0) minOf(declaredLength, 65536L) else 65536L')
edit(site,'if (declaredLength <= 0L || actualLength >= declaredLength) {','if ((responseCode in 200..299 || (url.host.endsWith(".googlevideo.com") && responseCode == 404)) && (responseCode == 204 || declaredLength == 0L || (actualLength >= minOf(declaredLength, 65536L) && actualLength > 0L))) {')
svc=java/"services/TestService.kt"
edit(svc,'strategy.isCompleted = true\n                    publish(strategies)', '''if (getPreferences().getBoolean("naskvoz_auto", false) &&
                        strategy.totalRequests > 0 && strategy.successCount == strategy.totalRequests) {
                        stopEngine()
                        delay(300)
                        strategy.siteResults.clear()
                        strategy.successCount = 0
                        strategy.currentProgress = 0
                        val confirm = options.copy(requestsCount = 3)
                        strategy.totalRequests = confirm.sites.size * confirm.requestsCount
                        if (configuration == null || !checkStrategy(strategy, strategies, configuration, confirm)) {
                            resetStrategyResult(strategy, confirm)
                        }
                    }
                    strategy.isCompleted = true
                    publish(strategies)''')
edit(svc,'val commands = content.replace','val allCommands = content.replace')
edit(svc,'val host = prefs.getStringNotNull("byedpi_proxy_ip", "127.0.0.1")','''val commands = if (prefs.getBoolean("naskvoz_auto", false)) {
            if (prefs.getBoolean("naskvoz_full", false)) allCommands.distinct().drop(18)
            else allCommands.distinct().take(18)
        } else allCommands
        val host = prefs.getStringNotNull("byedpi_proxy_ip", "127.0.0.1")''')
edit(svc,'return TestSettings(DomainListUtils.getActiveDomains(this).toList(), commands, host, port,', '''val sites = if (prefs.getBoolean("naskvoz_auto", false)) listOf(
            "https://www.youtube.com/",
            "https://discord.com/api/v10/gateway",
            "https://www.google.com/generate_204"
        ) else DomainListUtils.getActiveDomains(this).toList()
        return TestSettings(sites, commands, host, port,''')
main=java/"activities/MainActivity.kt"
edit(main,'import kotlinx.coroutines.launch','''import kotlinx.coroutines.launch
import kotlinx.coroutines.Job
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull''')
edit(main,'private lateinit var historyUtils: HistoryUtils','''private lateinit var historyUtils: HistoryUtils
    private var autoJob: Job? = null''')
edit(main,'AppStatus.Halted -> start()','''AppStatus.Halted -> if (autoJob?.isActive == true) {
                    autoJob?.cancel()
                    TestService.stop()
                } else autoStart()''')
edit(main,'    private fun start() {','''    private fun autoStart() {
        if (TestService.isRunning) return
        val prefs = getPreferences()
        autoJob = lifecycleScope.launch {
            try {
                binding.statusText.text = "Базовая проверка…"
                val sites = listOf("https://www.youtube.com/", "https://discord.com/api/v10/gateway", "https://www.google.com/generate_204")
                val baseline = SiteCheckUtils("127.0.0.1", 0).checkSitesAsync(sites, 1, 5, 3, false)
                if (baseline.all { it.second == 1 }) {
                    Toast.makeText(this@MainActivity, "HTTPS доступен без обхода. Видео и голос не проверены.", Toast.LENGTH_LONG).show()
                }
                prefs.edit(commit = true) {
                    putBoolean("naskvoz_auto", true)
                    putBoolean("byedpi_proxytest_usercommands", false)
                    putBoolean("byedpi_enable_cmd_settings", true)
                    putString("byedpi_mode", "vpn")
                    putString("byedpi_proxy_ip", "127.0.0.1")
                    putString("byedpi_proxy_port", "1080")
                    putString("byedpi_proxytest_requests", "1")
                    putString("byedpi_proxytest_timeout", "5")
                    putString("byedpi_proxytest_limit", "3")
                }
                var best: StrategyResult? = null
                for (full in listOf(false, true)) {
                    prefs.edit(commit = true) { putBoolean("naskvoz_full", full) }
                    binding.statusText.text = if (full) "Полный поиск…" else "Быстрый поиск…"
                    val oldRun = TestService.state.value.runId
                    TestService.start(this@MainActivity)
                    val result = withTimeoutOrNull(30 * 60 * 1000L) {
                        TestService.state.first { !it.isRunning && (it.runId != oldRun || it.failed) }
                    } ?: break
                    if (result.failed || result.wasInterrupted) break
                    best = result.strategies.filter {
                        it.isCompleted && it.totalRequests >= 9 && it.successCount == it.totalRequests
                    }.minByOrNull { it.command.length }
                    if (best != null) break
                }
                if (best == null) {
                    binding.statusText.text = "Подтверждённый профиль не найден"
                    return@launch
                }
                prefs.edit(commit = true) { putString("byedpi_cmd_args", best!!.command) }
                updateStrategyButton()
                binding.statusText.text = "Профиль подтверждён. Запуск…"
                start()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.e(TAG, "Automatic scan failed", e)
                binding.statusText.text = "Ошибка подбора"
            } finally {
                TestService.stop()
                prefs.edit { putBoolean("naskvoz_auto", false) }
            }
        }
    }

    private fun start() {''')
edit(main,'        unregisterReceiver(receiver)','''        autoJob?.cancel()
        unregisterReceiver(receiver)''')
print("Naskvoz Android patch applied")
