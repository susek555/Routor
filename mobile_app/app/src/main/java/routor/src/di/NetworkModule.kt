package routor.src.di

import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import de.jensklingenberg.ktorfit.Ktorfit
import io.ktor.client.HttpClient
import routor.src.data.token.SessionManager
import routor.src.network.HttpClientFactory
import routor.src.network.WebSocketService
import routor.src.network.api.AuthApi
import routor.src.network.api.RouteApi
import routor.src.network.api.createAuthApi
import routor.src.network.api.createRouteApi
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object NetworkModule {

    @Provides
    @Singleton
    fun provideHttpClient(
        sessionManager: SessionManager,
    ): HttpClient = HttpClientFactory.create(sessionManager)

    @Provides
    @Singleton
    fun provideKtorfit(
        httpClient: HttpClient,
    ): Ktorfit = Ktorfit.Builder()
        .baseUrl(HttpClientFactory.BASE_HTTPS_URL)
        .httpClient(httpClient)
        .build()

    @Provides
    @Singleton
    fun provideWebSocketService(
        httpClient: HttpClient,
    ): WebSocketService = WebSocketService(
        httpClient = httpClient,
        baseUrl = HttpClientFactory.BASE_WS_URL,
    )

    @Provides
    @Singleton
    fun provideAuthApi(ktorfit: Ktorfit): AuthApi = ktorfit.createAuthApi()

    @Provides
    @Singleton
    fun provideRouteApi(ktorfit: Ktorfit): RouteApi = ktorfit.createRouteApi()
}