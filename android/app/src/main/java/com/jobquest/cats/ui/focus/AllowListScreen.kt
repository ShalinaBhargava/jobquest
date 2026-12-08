package com.jobquest.cats.ui.focus

import com.jobquest.cats.ui.theme.Jq
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.jobquest.cats.container
import com.jobquest.cats.focus.InstalledApp
import com.jobquest.cats.net.Categories
import com.jobquest.cats.ui.components.rememberRemote
import kotlinx.coroutines.launch

@Composable
fun AllowListScreen(onBack: () -> Unit) {
    val container = LocalContext.current.container
    val scope = rememberCoroutineScope()
    val rules by container.allowList.observeRules().collectAsStateWithLifecycle(initialValue = emptyList())
    // Pull the laptop's latest categories into the cache when it's reachable; offline this is a no-op.
    val fresh = rememberRemote("/api/categories", Categories.serializer(), 0)
    var apps by remember { mutableStateOf<List<InstalledApp>?>(null) }
    var categories by remember { mutableStateOf<Categories?>(null) }
    var query by rememberSaveable { mutableStateOf("") }

    LaunchedEffect(fresh) {
        apps = container.allowList.launcherApps()
        categories = container.allowList.categories()
    }

    val decided = rules.associateBy { it.pkg }

    Column(Modifier.fillMaxSize()) {
        Row(Modifier.padding(horizontal = 8.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Jq.text) }
            Text("Allowed apps", style = MaterialTheme.typography.titleLarge, color = Jq.text)
        }
        Text(
            "Switched-on apps stay open during a session. Calls, messages, your keyboard and home screen always do. " +
                "Defaults come from JobQuest's categories.",
            color = Jq.muted,
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.padding(horizontal = 20.dp),
        )
        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            label = { Text("Search apps") },
            singleLine = true,
            colors = OutlinedTextFieldDefaults.colors(
                focusedTextColor = Jq.text, unfocusedTextColor = Jq.text,
                focusedBorderColor = Jq.accent, unfocusedBorderColor = Jq.line,
                focusedLabelColor = Jq.accent, unfocusedLabelColor = Jq.muted,
            ),
            modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp),
        )

        val list = apps
        val cats = categories
        if (list == null || cats == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = Jq.accent) }
            return
        }
        LazyColumn(contentPadding = PaddingValues(horizontal = 20.dp, vertical = 8.dp)) {
            items(list.filter { query.isBlank() || it.label.contains(query, ignoreCase = true) }, key = { it.pkg }) { app ->
                val category = container.allowList.categoryOf(app.pkg, cats)
                val rule = decided[app.pkg]
                val allowed = rule?.allowed ?: container.allowList.isProductive(app.pkg, cats)
                Row(
                    Modifier.fillMaxWidth().padding(vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    AppIcon(app.pkg, 40)
                    Column(Modifier.weight(1f)) {
                        Text(app.label, color = Jq.text)
                        Text(
                            listOfNotNull(category ?: "no category", rule?.let { "your choice" }).joinToString(" · "),
                            color = Jq.muted,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    Switch(
                        checked = allowed,
                        onCheckedChange = { scope.launch { container.allowList.setAllowed(app.pkg, it) } },
                        colors = SwitchDefaults.colors(checkedTrackColor = Jq.accent),
                    )
                }
            }
        }
    }
}
