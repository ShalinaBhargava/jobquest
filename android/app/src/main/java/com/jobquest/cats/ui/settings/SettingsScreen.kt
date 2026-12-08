package com.jobquest.cats.ui.settings

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.jobquest.cats.BuildConfig
import com.jobquest.cats.container
import com.jobquest.cats.net.BadRequestSetupException
import com.jobquest.cats.net.DevicesInfo
import com.jobquest.cats.net.JqJson
import com.jobquest.cats.net.LaptopFinder
import com.jobquest.cats.net.UnauthorizedException
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.ageLabel
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.theme.Jq
import kotlinx.coroutines.launch
import kotlinx.serialization.SerializationException

@Composable
private fun SyncPanel() {
    val container = LocalContext.current.container
    val scope = rememberCoroutineScope()
    val pending by container.sync.observePending().collectAsStateWithLifecycle(initialValue = 0)
    val lastUpload by container.settings.lastUsageUploadMs.collectAsStateWithLifecycle(initialValue = 0L)
    val lastError by container.settings.lastSyncError.collectAsStateWithLifecycle(initialValue = null)
    var result by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }

    Panel(title = "Sync") {
        Muted("Phone usage last sent: " + if (lastUpload == 0L) "never" else ageLabel(lastUpload))
        Muted(if (pending == 0) "Nothing waiting to send" else "$pending change${if (pending == 1) "" else "s"} waiting for the laptop")
        lastError?.let { Text(it, color = Jq.warn, style = MaterialTheme.typography.bodySmall) }
        result?.let { Text(it, color = Jq.good, style = MaterialTheme.typography.bodySmall) }
        OutlinedButton(enabled = !busy, onClick = {
            scope.launch {
                busy = true
                val flushError = container.sync.flush()
                val usage = container.sync.uploadUsage()
                result = when {
                    flushError != null -> null
                    usage.error != null -> null
                    else -> "Synced · ${usage.sent} usage slice${if (usage.sent == 1) "" else "s"} sent"
                }
                if (usage.error != null && flushError == null) container.settings.setLastSyncError(usage.error)
                busy = false
            }
        }) { Text(if (busy) "Syncing…" else "Sync now") }
    }
}

@Composable
fun SettingsScreen() {
    val context = LocalContext.current
    val container = context.container
    val scope = rememberCoroutineScope()
    val savedUrl by container.settings.serverUrl.collectAsStateWithLifecycle(initialValue = null)
    val savedToken by container.settings.token.collectAsStateWithLifecycle(initialValue = "")

    var url by rememberSaveable { mutableStateOf("") }
    var token by rememberSaveable { mutableStateOf("") }
    var status by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var busy by remember { mutableStateOf(false) }

    LaunchedEffect(savedUrl, savedToken) {
        if (url.isBlank()) url = savedUrl.orEmpty()
        if (token.isBlank()) token = savedToken
    }

    suspend fun connect(candidate: String) {
        val normalized = candidate.trim().let { if ("://" in it) it else "http://$it" }.trimEnd('/')
        status = try {
            val body = container.client.probe(normalized, token)
            if (body == null) {
                "Nothing answered at $normalized" to false
            } else {
                val info = JqJson.decodeFromString(DevicesInfo.serializer(), body)
                container.settings.savePairing(normalized, token)
                url = normalized
                "Connected to JobQuest (API v${info.apiVersion})" to true
            }
        } catch (e: UnauthorizedException) {
            url = normalized
            "Found JobQuest, but it needs the token from the laptop's Setup page" to false
        } catch (e: BadRequestSetupException) {
            e.message.orEmpty() to false
        } catch (e: SerializationException) {
            "Something answered at $normalized, but it isn't JobQuest" to false
        }
    }

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Settings", style = MaterialTheme.typography.headlineSmall)

        Panel(title = "Laptop") {
            Muted(savedUrl?.let { "Paired with $it" } ?: "Not paired yet - dashboards need the laptop.")
            OutlinedTextField(
                value = url,
                onValueChange = { url = it },
                label = { Text("Address") },
                placeholder = { Text("http://192.168.1.20:8765") },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = token,
                onValueChange = { token = it },
                label = { Text("Token (only if the laptop asks for one)") },
                singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
                modifier = Modifier.fillMaxWidth(),
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(enabled = !busy && url.isNotBlank(), onClick = {
                    scope.launch {
                        busy = true
                        connect(url)
                        busy = false
                    }
                }) { Text("Connect") }
                OutlinedButton(enabled = !busy, onClick = {
                    scope.launch {
                        busy = true
                        status = "Looking on this Wi-Fi…" to true
                        val found = LaptopFinder.find(context, container.client, token)
                        if (found == null) {
                            status = "Couldn't find JobQuest on this network. Is the laptop on and on the same Wi-Fi?" to false
                        } else {
                            connect(found)
                        }
                        busy = false
                    }
                }) { Text("Find laptop") }
            }
            status?.let { (text, ok) ->
                Text(text, color = if (ok) Jq.good else Jq.warn, style = MaterialTheme.typography.bodySmall)
            }
            if (savedUrl != null) {
                TextButton(onClick = {
                    scope.launch {
                        container.settings.clearPairing()
                        url = ""
                        token = ""
                        status = null
                    }
                }) { Text("Forget this laptop") }
            }
        }

        SyncPanel()

        Panel(title = "Where's the address?") {
            Muted("On the laptop, open JobQuest → Setup. It shows an address like http://192.168.1.20:8765.")
            Muted("On the Android emulator, the laptop is always ${LaptopFinder.EMULATOR_HOST}.")
        }

        Muted("JobQuest ${BuildConfig.VERSION_NAME}")
    }
}
