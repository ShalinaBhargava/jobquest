package com.jobquest.cats.net

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import java.net.Inet4Address

/**
 * The laptop does not announce itself (no mDNS), so look for it: the emulator's host alias
 * first, then every address on the phone's own /24, a few dozen at a time.
 */
object LaptopFinder {
    const val DEFAULT_PORT = 8765
    const val EMULATOR_HOST = "http://10.0.2.2:$DEFAULT_PORT"

    suspend fun find(context: Context, client: JobQuestClient, token: String, port: Int = DEFAULT_PORT): String? {
        val candidates = listOf("http://10.0.2.2:$port") + subnetHosts(context).map { "http://$it:$port" }
        for (batch in candidates.chunked(32)) {
            val hit = coroutineScope {
                batch.map { url -> async { if (answers(client, url, token)) url else null } }
                    .awaitAll()
                    .firstOrNull { it != null }
            }
            if (hit != null) return hit
        }
        return null
    }

    /** Scanning only makes sense on Wi-Fi or ethernet; on mobile data the "subnet" is the carrier's. */
    fun onLocalNetwork(context: Context): Boolean {
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return false
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
        return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
    }

    /** A 401 still means JobQuest is there - it just wants the token. */
    private suspend fun answers(client: JobQuestClient, url: String, token: String): Boolean = try {
        client.probe(url, token, quick = true) != null
    } catch (e: UnauthorizedException) {
        true
    } catch (e: BadRequestSetupException) {
        false
    }

    private fun subnetHosts(context: Context): List<String> {
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return emptyList()
        val props = cm.getLinkProperties(cm.activeNetwork) ?: return emptyList()
        val own = props.linkAddresses
            .map { it.address }
            .filterIsInstance<Inet4Address>()
            .firstOrNull { !it.isLoopbackAddress }
            ?: return emptyList()
        val b = own.address.map { it.toInt() and 0xFF }
        return (1..254).filter { it != b[3] }.map { "${b[0]}.${b[1]}.${b[2]}.$it" }
    }
}
